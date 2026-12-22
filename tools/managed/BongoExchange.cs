using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.InteropServices;
using BongoCat;
using BongoCat.SteamJsonParser;
using Steam.Exchanges;
using Steamworks;

[assembly: System.Runtime.CompilerServices.RuntimeCompatibility]

namespace BongoHelper
{
    [StructLayout(LayoutKind.Sequential)]
    public sealed class DuplicateExchangeV5
    {
        // Terminal states are published after their inventory evidence and UI cleanup.
        public const int Idle = 0, Pending = 1, Success = 2, Blocked = 3, Failed = 4, Unknown = 5;
        public static DuplicateExchangeV5 Instance;
        private static GCHandle _pin;
        public volatile int State;
        public int Serial, Completed, CosmeticSpare, EmoteSpare, OutputId, Submitted;
        public int OutputOwnedBefore = -1;
        public static string Message = string.Empty;
        public static string OutputName = string.Empty;

        public delegate int[] DefinitionIdsProvider();
        internal static DefinitionIdsProvider DefinitionIdsOverride;

        private static readonly BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
        private static readonly BindingFlags AnyInstance =
            BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        private static readonly BindingFlags AnyStatic =
            BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;

        private static readonly FieldInfo BusyField = typeof(ItemExchange).GetField("_isExchanging", Private);
        private static readonly FieldInfo SlotsField = typeof(ItemExchange).GetField("_exchangeSlots", Private);
        private static readonly FieldInfo PossibleField = typeof(ItemExchange).GetField("_possibleExchanges", Private);

        // Tabs & tab groups (2026-12-22 removed _currentCategoryTabIndex in favor of _categoryTabs/_tabGroups)
        private static readonly FieldInfo CategoryTabsField = typeof(ItemExchange).GetField("_categoryTabs", Private);
        private static readonly FieldInfo TabGroupsField = typeof(ItemExchange).GetField("_tabGroups", Private);
        private static readonly FieldInfo LegacyTabField =
            typeof(ItemExchange).GetField("_currentCategoryTabIndex", Private);
        private static readonly FieldInfo TabsCurrentField = typeof(Tabs).GetField("_currentTab", Private);
        private static readonly PropertyInfo TabsCurrentProp = typeof(Tabs).GetProperty("CurrentTab", AnyInstance);
        private static readonly MethodInfo TabsShowMethod = typeof(Tabs).GetMethod(
            "ShowTab", Private, null, new Type[] { typeof(int), typeof(bool) }, null);
        private static readonly MethodInfo TabsFinishFadeMethod = typeof(Tabs).GetMethod(
            "FinishFade", Private, null, Type.EmptyTypes, null);

        // Recipes (2026-12-22 moved _exchanges onto ExchangeTransaction _transaction)
        private static readonly FieldInfo TransactionField = typeof(ItemExchange).GetField("_transaction", Private);
        private static readonly FieldInfo TransactionRecipesField =
            TransactionField == null ? null : TransactionField.FieldType.GetField("_exchanges", Private);
        private static readonly FieldInfo LegacyRecipesField = typeof(ItemExchange).GetField("_exchanges", Private);

        // Filter toggles (2026-12-22 removed public ExcludeEventItems/AllowFavoriteItems properties)
        private static readonly FieldInfo ExcludeEventItemsField =
            typeof(ItemExchange).GetField("_excludeEventItems", Private);
        private static readonly FieldInfo AllowFavoriteItemsField =
            typeof(ItemExchange).GetField("_allowAutoSlotFavorites", Private);
        private static readonly PropertyInfo LegacyExcludeEventProp =
            typeof(ItemExchange).GetProperty("ExcludeEventItems", AnyInstance);
        private static readonly PropertyInfo LegacyAllowFavoriteProp =
            typeof(ItemExchange).GetProperty("AllowFavoriteItems", AnyInstance);
        private static readonly FieldInfo ToggleKeyField =
            typeof(PlayerPrefsToggle).GetField("_playerPrefsKey", Private);
        private static readonly FieldInfo ToggleDefaultField =
            typeof(PlayerPrefsToggle).GetField("_defaultValue", Private);

        // SteamItemRuntime (2026-12-22 replaced QualityCategoryWithInfo with ExchangeGroup and added CurrentlyInTrash)
        private static readonly FieldInfo ItemExchangeGroupField =
            typeof(SteamItemRuntime).GetField("ExchangeGroup", AnyInstance);
        private static readonly FieldInfo ItemTrashField =
            typeof(SteamItemRuntime).GetField("CurrentlyInTrash", AnyInstance);

        // TrashCan guard (added in 2026-12-22)
        private static readonly Type TrashCanType = typeof(ItemExchange).Assembly.GetType("Steam.TrashCan");
        private static readonly FieldInfo TrashCanInstanceField =
            TrashCanType == null ? null : TrashCanType.GetField("Instance", AnyStatic);
        private static readonly FieldInfo TrashCanInModeField =
            TrashCanType == null ? null : TrashCanType.GetField("InTrashMode", AnyInstance);

        private static readonly FieldInfo GeneratorTagField =
            typeof(SteamGenerator).GetField("_tagWithValue", Private);
        private static readonly FieldInfo GeneratorEntriesField =
            typeof(SteamGenerator).GetField("_bundleEntries", Private);
        private static readonly MethodInfo SteamInventoryPtrMethod = ResolveSteamInventoryPtrMethod();

        private static ItemExchange _exchange;
        private static CatInventory _inventory;
        private static Dictionary<SteamItemRuntime, long> _before;
        private static Dictionary<SteamItemRuntime, int> _inputs;
        private static Dictionary<SteamItemRuntime, long> _outputs;
        private static bool _opened, _submitted;
        private static int _oldTab, _targetTab, _lastGroup = 1;
        private static readonly string[] QualityTags = { "common", "uncommon", "rare", "epic" };
        private static readonly string[] OutputQualityTags = { "uncommon", "rare", "epic", "legendary" };

        private sealed class TagCatalog
        {
            public bool Loaded;
            public Dictionary<string, List<int>> ItemsByTag;
        }

        [DllImport("steam_api64", CallingConvention = CallingConvention.Cdecl,
            EntryPoint = "SteamAPI_SteamInventory_v003")]
        private static extern IntPtr NativeSteamInventoryV003();

        [DllImport("steam_api64", CallingConvention = CallingConvention.Cdecl,
            EntryPoint = "SteamAPI_ISteamInventory_GetItemDefinitionIDs")]
        private static extern byte NativeGetItemDefinitionIDs(
            IntPtr instancePtr, IntPtr pItemDefIDs, ref uint punItemDefIDsArraySize);

        private static MethodInfo ResolveSteamInventoryPtrMethod()
        {
            Type context = typeof(SteamInventory).Assembly.GetType("Steamworks.CSteamAPIContext");
            return context == null ? null : context.GetMethod(
                "GetSteamInventory", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        }

        public static void Initialize()
        {
            if (Instance != null)
                return;
            bool hasTab = (CategoryTabsField != null && (TabsCurrentProp != null || TabsCurrentField != null))
                || LegacyTabField != null;
            bool hasRecipes = (TransactionField != null && TransactionRecipesField != null)
                || LegacyRecipesField != null;
            bool hasExclude = ExcludeEventItemsField != null || LegacyExcludeEventProp != null;
            bool hasFavorites = AllowFavoriteItemsField != null || LegacyAllowFavoriteProp != null;
            if (BusyField == null || SlotsField == null || PossibleField == null
                || !hasTab || !hasRecipes || !hasExclude || !hasFavorites)
                throw new MissingFieldException("Native item exchange layout is unavailable.");
            DuplicateExchangeV5 receiver = new DuplicateExchangeV5();
            _pin = GCHandle.Alloc(receiver, GCHandleType.Pinned);
            Instance = receiver;
        }

        private static bool IsUnityAlive(object obj)
        {
            if (obj == null)
                return false;
            UnityEngine.Object unityObj = obj as UnityEngine.Object;
            if (!object.ReferenceEquals(unityObj, null) && unityObj == null)
                return false;
            return true;
        }

        private static bool Busy()
        {
            return (bool)BusyField.GetValue(_exchange);
        }

        private static bool SameOwners()
        {
            return _exchange != null && _inventory != null
                && object.ReferenceEquals(_exchange, ItemExchange.Instance)
                && object.ReferenceEquals(_inventory, CatInventory.Instance);
        }

        private static long Quantity(SteamItemRuntime item)
        {
            return item.RuntimeData.GetTotalQuantity();
        }

        private static long ItemInTrash(SteamItemRuntime item)
        {
            if (ItemTrashField == null || item == null)
                return 0L;
            return (long)ItemTrashField.GetValue(item);
        }

        private static bool InTrashMode()
        {
            if (TrashCanInstanceField == null || TrashCanInModeField == null)
                return false;
            object trashCan = TrashCanInstanceField.GetValue(null);
            if (!IsUnityAlive(trashCan))
                return false;
            return (bool)TrashCanInModeField.GetValue(trashCan);
        }

        private static int ItemGroup(SteamItemRuntime item)
        {
            if (item == null || item.IsConsumable)
                return -1;
            if (ItemExchangeGroupField != null)
            {
                int group = Convert.ToInt32(ItemExchangeGroupField.GetValue(item));
                if (group == 1)
                    return 0;
                if (group == 2)
                    return 1;
                return -1;
            }
            if (item.IsCosmetic)
                return 0;
            if (item.IsEmote || item.IsUiTheme)
                return 1;
            return -1;
        }

        private static bool ReadToggle(FieldInfo toggleField, PropertyInfo legacyProperty, bool fallback)
        {
            if (toggleField != null)
            {
                PlayerPrefsToggle toggle = toggleField.GetValue(_exchange) as PlayerPrefsToggle;
                if (!IsUnityAlive(toggle))
                    return fallback;
                if (ToggleKeyField != null)
                {
                    string key = ToggleKeyField.GetValue(toggle) as string;
                    if (!string.IsNullOrEmpty(key))
                    {
                        bool defaultValue = ToggleDefaultField != null
                            && (bool)ToggleDefaultField.GetValue(toggle);
                        return UnityEngine.PlayerPrefs.GetInt(key, defaultValue ? 1 : 0) == 1;
                    }
                }
                return toggle.Value;
            }
            if (legacyProperty != null)
                return (bool)legacyProperty.GetValue(_exchange, null);
            return fallback;
        }

        private static bool ExcludeEventItems()
        {
            return ReadToggle(ExcludeEventItemsField, LegacyExcludeEventProp, false);
        }

        private static bool AllowFavoriteItems()
        {
            return ReadToggle(AllowFavoriteItemsField, LegacyAllowFavoriteProp, false);
        }

        private static List<SteamTagExchange> GetRecipes()
        {
            if (TransactionField != null && TransactionRecipesField != null)
            {
                object transaction = TransactionField.GetValue(_exchange);
                if (!IsUnityAlive(transaction))
                    return null;
                return TransactionRecipesField.GetValue(transaction) as List<SteamTagExchange>;
            }
            if (LegacyRecipesField != null)
                return LegacyRecipesField.GetValue(_exchange) as List<SteamTagExchange>;
            return null;
        }

        private static Tabs CategoryTabs()
        {
            Tabs tabs = CategoryTabsField == null ? null : CategoryTabsField.GetValue(_exchange) as Tabs;
            if (IsUnityAlive(tabs))
                return tabs;
            return _inventory != null && IsUnityAlive(_inventory.Tabs) ? _inventory.Tabs : null;
        }

        private static void FinishTabFade()
        {
            Tabs tabs = CategoryTabs();
            if (tabs != null && TabsFinishFadeMethod != null)
                TabsFinishFadeMethod.Invoke(tabs, null);
        }

        private static int CurrentTab()
        {
            Tabs tabs = CategoryTabs();
            if (tabs != null)
            {
                if (TabsCurrentProp != null)
                    return (int)TabsCurrentProp.GetValue(tabs, null);
                if (TabsCurrentField != null)
                    return (int)TabsCurrentField.GetValue(tabs);
            }
            if (LegacyTabField != null)
                return (int)LegacyTabField.GetValue(_exchange);
            throw new MissingFieldException("Native exchange tab state is unavailable.");
        }

        private static int ResolveTargetTab(int group, int currentTab)
        {
            int wantedGroup = group == 0 ? 1 : 2;
            IList tabGroups = TabGroupsField == null ? null : TabGroupsField.GetValue(_exchange) as IList;
            if (tabGroups != null && tabGroups.Count > 0)
            {
                if (currentTab >= 0 && currentTab < tabGroups.Count
                    && Convert.ToInt32(tabGroups[currentTab]) == wantedGroup)
                    return currentTab;
                for (int i = 0; i < tabGroups.Count; ++i)
                    if (Convert.ToInt32(tabGroups[i]) == wantedGroup)
                        return i;
            }
            if (group == 0 && currentTab >= 0 && currentTab <= 2)
                return currentTab;
            if (group == 1 && (currentTab == 3 || currentTab == 4))
                return currentTab;
            return group == 0 ? 0 : 3;
        }

        private static void SwitchTab(int tab)
        {
            Tabs tabs = CategoryTabs();
            if (tabs == null)
                return;
            // Use ShowTab(tab, false) when available so DOTween fade does not delay _currentTab.
            if (TabsShowMethod != null)
                TabsShowMethod.Invoke(tabs, new object[] { tab, false });
            else
                tabs.OpenTab(tab);
        }

        private static bool Eligible(SteamItemRuntime item)
        {
            int quality = (int)item.QualityCategory;
            return quality >= 0 && quality <= 3
                && ItemGroup(item) >= 0
                && (!ExcludeEventItems() || !item.IsEventItem)
                && (AllowFavoriteItems() || !item.IsFavorite)
                && item.CurrentlyInExchangeSlot == 0
                && ItemInTrash(item) == 0;
        }

        private static string DefinitionProperty(int id, string name)
        {
            const uint initialCapacity = 256, maximumCapacity = 65536;
            SteamItemDef_t definition = new SteamItemDef_t(id);
            uint capacity = initialCapacity;
            while (capacity <= maximumCapacity)
            {
                uint size = capacity;
                string value;
                if (!SteamInventory.GetItemDefinitionProperty(definition, name, out value, ref size))
                {
                    if (size <= capacity || size >= maximumCapacity)
                        return null;
                    capacity = size + 1;
                    continue;
                }
                if (size < capacity)
                    return value;
                if (capacity == maximumCapacity)
                    return null;
                uint next = size > capacity ? size + 1 : capacity * 2;
                capacity = next > maximumCapacity ? maximumCapacity : next;
            }
            return null;
        }

        private static int[] GetDefinitionIds()
        {
            if (DefinitionIdsOverride != null)
                return DefinitionIdsOverride();
            try
            {
                IntPtr inventory = IntPtr.Zero;
                if (SteamInventoryPtrMethod != null)
                    inventory = (IntPtr)SteamInventoryPtrMethod.Invoke(null, null);
                if (inventory == IntPtr.Zero)
                    inventory = NativeSteamInventoryV003();
                if (inventory == IntPtr.Zero)
                    return null;
                uint count = 0;
                if (NativeGetItemDefinitionIDs(inventory, IntPtr.Zero, ref count) == 0
                    || count == 0 || count > 65536)
                    return null;
                int[] ids = new int[count];
                GCHandle pin = GCHandle.Alloc(ids, GCHandleType.Pinned);
                try
                {
                    uint actual = count;
                    if (NativeGetItemDefinitionIDs(inventory, pin.AddrOfPinnedObject(), ref actual) == 0
                        || actual == 0 || actual > count)
                        return null;
                    if (actual == count)
                        return ids;
                    int[] trimmed = new int[actual];
                    for (int i = 0; i < actual; ++i)
                        trimmed[i] = ids[i];
                    return trimmed;
                }
                finally
                {
                    pin.Free();
                }
            }
            catch (DllNotFoundException)
            {
                return null;
            }
            catch (EntryPointNotFoundException)
            {
                return null;
            }
        }

        private static Dictionary<string, List<int>> LoadTagCatalog(TagCatalog cache)
        {
            if (cache.Loaded)
                return cache.ItemsByTag;
            cache.Loaded = true;
            int[] ids = GetDefinitionIds();
            if (ids == null || ids.Length == 0)
                return null;
            Dictionary<string, List<int>> byTag =
                new Dictionary<string, List<int>>(StringComparer.OrdinalIgnoreCase);
            foreach (int defId in ids)
            {
                if (defId <= 0)
                    continue;
                string type = DefinitionProperty(defId, "type");
                if (string.IsNullOrEmpty(type))
                    return null;
                if (type != "item")
                    continue;
                string tags = DefinitionProperty(defId, "tags");
                if (tags == null)
                    return null;
                if (string.IsNullOrWhiteSpace(tags))
                    continue;
                foreach (string raw in tags.Split(';'))
                {
                    string token = raw.Trim();
                    if (!token.StartsWith("cosmetics_quality:", StringComparison.OrdinalIgnoreCase)
                        && !token.StartsWith("emote_quality:", StringComparison.OrdinalIgnoreCase))
                        continue;
                    List<int> list;
                    if (!byTag.TryGetValue(token, out list))
                    {
                        list = new List<int>();
                        byTag[token] = list;
                    }
                    list.Add(defId);
                }
            }
            cache.ItemsByTag = byTag;
            return byTag;
        }

        private static string CheckGeneratorByTags(int id, string expectedOutputTag,
            SteamItemBase recipeOutput, SteamItemIdReference catalog, TagCatalog tagCatalog)
        {
            // Steam strips generator drop tables ("bundle") on the client side.
            // Verify the matching local SteamGenerator and every live Steam item carrying its output tag.
            SteamGenerator generator = recipeOutput as SteamGenerator;
            if (generator == null || generator.Id != id || string.IsNullOrWhiteSpace(expectedOutputTag))
                return "exchange_definition_unavailable";
            if (GeneratorTagField != null)
            {
                string generatorTag = GeneratorTagField.GetValue(generator) as string;
                if (string.IsNullOrWhiteSpace(generatorTag)
                    || !string.Equals(generatorTag.Trim(), expectedOutputTag, StringComparison.OrdinalIgnoreCase))
                    return "exchange_definition_unavailable";
            }
            if (GeneratorEntriesField != null)
            {
                List<SteamGenerator.BundleEntry> entries =
                    GeneratorEntriesField.GetValue(generator) as List<SteamGenerator.BundleEntry>;
                if (entries != null)
                    foreach (SteamGenerator.BundleEntry entry in entries)
                    {
                        if (entry.Item == null)
                            continue;
                        SteamItemRuntime localItem;
                        if (!catalog.TryGetItem(entry.Item.Id, out localItem) || localItem == null)
                            return "missing_exchange_item:" + entry.Item.Id.ToString();
                    }
            }
            Dictionary<string, List<int>> byTag = LoadTagCatalog(tagCatalog);
            List<int> liveIds;
            if (byTag == null || !byTag.TryGetValue(expectedOutputTag, out liveIds) || liveIds.Count == 0)
                return "exchange_definition_unavailable";
            foreach (int itemId in liveIds)
            {
                SteamItemRuntime item;
                if (!catalog.TryGetItem(itemId, out item) || item == null)
                    return "missing_exchange_item:" + itemId.ToString();
            }
            return null;
        }

        private static string CheckOutput(int id, string expectedOutputTag, SteamItemBase recipeOutput,
            SteamItemIdReference catalog, HashSet<int> checkedOutputs, TagCatalog tagCatalog, int depth)
        {
            if (checkedOutputs.Contains(id))
                return null;
            if (id <= 0 || depth >= 16 || checkedOutputs.Count >= 8192)
                return "exchange_definition_unavailable";
            string type = DefinitionProperty(id, "type");
            if (type == "item")
            {
                SteamItemRuntime item;
                if (!catalog.TryGetItem(id, out item) || item == null)
                    return "missing_exchange_item:" + id.ToString();
            }
            else if (type == "bundle" || type == "generator" || type == "playtimegenerator")
            {
                string bundle = DefinitionProperty(id, "bundle");
                if (string.IsNullOrWhiteSpace(bundle))
                {
                    if (type == "bundle")
                        return "exchange_definition_unavailable";
                    string tagProblem = CheckGeneratorByTags(
                        id, expectedOutputTag, recipeOutput, catalog, tagCatalog);
                    if (tagProblem != null)
                        return tagProblem;
                }
                else
                {
                    foreach (string entry in bundle.Split(';'))
                    {
                        string[] parts = entry.Trim().Split('x');
                        int child, amount;
                        if (parts.Length > 2 || !int.TryParse(parts[0], out child) || child <= 0
                            || (parts.Length == 2 && (!int.TryParse(parts[1], out amount) || amount <= 0)))
                            return "exchange_definition_unavailable";
                        string problem = CheckOutput(
                            child, expectedOutputTag, recipeOutput, catalog,
                            checkedOutputs, tagCatalog, depth + 1);
                        if (problem != null)
                            return problem;
                    }
                }
            }
            else
                return "exchange_definition_unavailable";
            checkedOutputs.Add(id);
            return null;
        }

        private static List<SteamItemRuntime> Plan(int group, List<SteamTagExchange> recipes,
            HashSet<int> checkedOutputs, TagCatalog tagCatalog, out int spare, ref string catalogProblem)
        {
            List<SteamItemRuntime> best = new List<SteamItemRuntime>();
            long bestTotal = 0;
            spare = 0;
            for (int quality = 0; quality <= 3; ++quality)
            {
                string prefix = group == 0 ? "cosmetics_quality:" : "emote_quality:";
                string tag = prefix + QualityTags[quality];
                string expectedOutputTag = prefix + OutputQualityTags[quality];
                List<SteamItemRuntime> candidates = new List<SteamItemRuntime>();
                long total = 0;
                foreach (SteamItemRuntime item in _inventory.Items)
                {
                    if (!Eligible(item) || (int)item.QualityCategory != quality
                        || ItemGroup(item) != group)
                        continue;
                    if (!item.Data.HasTagWithValue(tag))
                        continue;
                    long extra = Math.Max(Quantity(item) - 1, 0);
                    total += extra;
                    for (int i = 0; i < Math.Min(extra, 10) && candidates.Count < 10; ++i)
                        candidates.Add(item);
                }
                spare = (int)Math.Max(spare, Math.Min(total, 2147483647L));
                if (candidates.Count != 10 || total <= bestTotal)
                    continue;
                SteamTagExchange recipe = recipes.Find(candidate =>
                    candidate != null && candidates[0].Data.HasTagWithValue(candidate.InputTagValue));
                SteamItemIdReference catalog = SteamItemIdReference.Inst;
                string problem = recipe == null || recipe.InputAmount != 10 || recipe.InputTagValue != tag
                    || catalog == null
                    ? "exchange_definition_unavailable"
                    : CheckOutput(recipe.Id, expectedOutputTag, recipe.OutputItem,
                        catalog, checkedOutputs, tagCatalog, 0);
                if (problem == null)
                    foreach (SteamItemRuntime input in candidates)
                    {
                        SteamItemRuntime item;
                        if (!catalog.TryGetItem(input.Id, out item) || item == null)
                        {
                            problem = "missing_exchange_item:" + input.Id.ToString();
                            break;
                        }
                    }
                if (problem != null)
                {
                    if (catalogProblem == null || problem.StartsWith("missing_exchange_item:"))
                        catalogProblem = problem;
                    continue;
                }
                bestTotal = total;
                best = candidates;
            }
            return best;
        }

        public void Run()
        {
            if (State == Pending || State == Unknown)
                return;
            ++Serial;
            State = Pending;
            Submitted = 0;
            Message = OutputName = string.Empty;
            OutputId = 0;
            OutputOwnedBefore = -1;
            _opened = _submitted = false;
            _exchange = ItemExchange.Instance;
            _inventory = CatInventory.Instance;
            try
            {
                if (!SameOwners() || !_inventory.IsInitialized || _inventory.FetchingItems)
                {
                    Message = "inventory_loading";
                    State = Blocked;
                    return;
                }
                if (!_exchange.isActiveAndEnabled)
                {
                    Message = "exchange_inactive";
                    State = Blocked;
                    return;
                }
                if (Busy() || _exchange.IsVisible || _exchange.HasItemsSlotted)
                {
                    Message = "user_exchange";
                    State = Blocked;
                    return;
                }
                if (InTrashMode())
                {
                    Message = "user_trash";
                    State = Blocked;
                    return;
                }
                foreach (SteamItemRuntime item in _inventory.Items)
                    if (item.CurrentlyInExchangeSlot != 0 || ItemInTrash(item) != 0)
                    {
                        Message = "reserved_items";
                        State = Blocked;
                        return;
                    }
                int cosmeticSpare, emoteSpare;
                List<SteamTagExchange> recipes = GetRecipes();
                if (recipes == null)
                {
                    Message = "exchange_definition_unavailable";
                    State = Blocked;
                    return;
                }
                HashSet<int> checkedOutputs = new HashSet<int>();
                TagCatalog tagCatalog = new TagCatalog();
                string catalogProblem = null;
                List<SteamItemRuntime> cosmetics = Plan(0, recipes, checkedOutputs, tagCatalog,
                    out cosmeticSpare, ref catalogProblem);
                List<SteamItemRuntime> emotes = Plan(1, recipes, checkedOutputs, tagCatalog,
                    out emoteSpare, ref catalogProblem);
                CosmeticSpare = cosmeticSpare;
                EmoteSpare = emoteSpare;
                int group = cosmetics.Count == 10 && emotes.Count == 10 ? 1 - _lastGroup
                    : cosmetics.Count == 10 ? 0 : 1;
                List<SteamItemRuntime> plan = group == 0 ? cosmetics : emotes;
                if (plan.Count != 10)
                {
                    Message = catalogProblem ?? "insufficient_duplicates";
                    State = catalogProblem == null ? Idle : Blocked;
                    return;
                }
                _before = new Dictionary<SteamItemRuntime, long>();
                _inputs = new Dictionary<SteamItemRuntime, int>();
                _outputs = new Dictionary<SteamItemRuntime, long>();
                foreach (SteamItemRuntime item in plan)
                {
                    if (!_inputs.ContainsKey(item))
                    {
                        _inputs[item] = 0;
                        _before[item] = Quantity(item);
                    }
                    ++_inputs[item];
                }
                foreach (SteamItemRuntime item in _inventory.Items)
                    if ((int)item.QualityCategory == (int)plan[0].QualityCategory + 1
                        && ItemGroup(item) == group)
                        _outputs[item] = Quantity(item);
                FinishTabFade();
                _oldTab = CurrentTab();
                _targetTab = ResolveTargetTab(group, _oldTab);
                _opened = true;
                _exchange.OpenExchange();
                if (_targetTab != _oldTab)
                    SwitchTab(_targetTab);
                foreach (SteamItemRuntime item in plan)
                    _exchange.SlotItem(item, 1);

                ValidateSlots(plan);
                if (_inventory.FetchingItems || !_inventory.IsInitialized)
                    throw new InvalidOperationException("Inventory refreshed during preparation.");
                foreach (KeyValuePair<SteamItemRuntime, int> input in _inputs)
                    if (Quantity(input.Key) != _before[input.Key] || !EligibleAfterSlot(input.Key)
                        || _before[input.Key] - input.Value < 1)
                        throw new InvalidOperationException("Selected duplicates changed before submission.");

                _lastGroup = group;
                _submitted = true;
                Submitted = 1;
                State = Pending;
                _exchange.TryExchange();
                // The watcher belongs to the game's main loop and survives helper detachment.
                _exchange.StartCoroutine(Watch());
            }
            catch (Exception error)
            {
                Message = error.GetType().Name + ": " + error.Message;
                if (_submitted && SameOwners() && Busy())
                {
                    try
                    {
                        _exchange.StartCoroutine(Watch());
                        return;
                    }
                    catch (Exception watchError) { Message += " | " + watchError.Message; }
                }
                try { Restore(); }
                catch (Exception cleanup) { Message += " | " + cleanup.Message; }
                State = _submitted ? Unknown : Failed;
            }
        }

        private static bool EligibleAfterSlot(SteamItemRuntime item)
        {
            return (AllowFavoriteItems() || !item.IsFavorite)
                && (!ExcludeEventItems() || !item.IsEventItem)
                && ItemInTrash(item) == 0;
        }

        private static void ValidateSlots(List<SteamItemRuntime> plan)
        {
            List<ExchangeSlot> slots = (List<ExchangeSlot>)SlotsField.GetValue(_exchange);
            if (slots == null || slots.Count != 10 || (int)PossibleField.GetValue(_exchange) != 1 || Busy())
                throw new InvalidOperationException("Native exchange did not prepare exactly one batch.");
            int expectedGroup = ItemGroup(plan[0]);
            if (expectedGroup < 0)
                throw new InvalidOperationException("Native exchange plan group is invalid.");
            Dictionary<SteamItemRuntime, int> actual = new Dictionary<SteamItemRuntime, int>();
            foreach (ExchangeSlot slot in slots)
            {
                SteamItemRuntime item = slot.ItemSlotted;
                if (item == null || slot.SlottedAmount != 1
                    || item.QualityCategory != plan[0].QualityCategory
                    || ItemGroup(item) != expectedGroup)
                    throw new InvalidOperationException("Native exchange slots do not match the plan.");
                if (!actual.ContainsKey(item))
                    actual[item] = 0;
                ++actual[item];
            }
            if (actual.Count != _inputs.Count)
                throw new InvalidOperationException("Native exchange inputs changed.");
            foreach (KeyValuePair<SteamItemRuntime, int> input in _inputs)
                if (!actual.ContainsKey(input.Key) || actual[input.Key] != input.Value)
                    throw new InvalidOperationException("Native exchange inputs changed.");
        }

        private IEnumerator Watch()
        {
            while (true)
            {
                bool waiting;
                try
                {
                    if (!SameOwners())
                        throw new InvalidOperationException("Exchange or inventory owner changed.");
                    waiting = Busy() || _inventory.FetchingItems || !_inventory.IsInitialized;
                }
                catch (Exception error)
                {
                    Message = error.GetType().Name + ": " + error.Message;
                    State = Unknown;
                    yield break;
                }
                if (waiting)
                {
                    yield return null;
                    continue;
                }
                int result = Unknown;
                try
                {
                    bool unchanged = true, consumed = true;
                    foreach (KeyValuePair<SteamItemRuntime, int> input in _inputs)
                    {
                        long quantity = Quantity(input.Key);
                        unchanged &= quantity == _before[input.Key];
                        consumed &= quantity == _before[input.Key] - input.Value && quantity >= 1;
                    }
                    foreach (KeyValuePair<SteamItemRuntime, long> output in _outputs)
                        if (Quantity(output.Key) > output.Value)
                        {
                            OutputId = output.Key.Id;
                            OutputName = output.Key.ItemName;
                            OutputOwnedBefore = output.Value > 0 ? 1 : 0;
                            break;
                        }
                    if (consumed && OutputId != 0)
                    {
                        ++Completed;
                        Message = "confirmed";
                        result = Success;
                    }
                    else if (unchanged)
                    {
                        Message = "native_exchange_failed";
                        result = Failed;
                    }
                    else
                        Message = "inventory_result_uncertain";
                    Restore();
                }
                catch (Exception error)
                {
                    Message = error.GetType().Name + ": " + error.Message;
                    result = Unknown;
                }
                State = result;
                yield break;
            }
        }

        private static void Restore()
        {
            if (!_opened || !SameOwners() || Busy())
                return;
            if (_exchange.IsVisible && CurrentTab() == _targetTab)
            {
                if (!_submitted)
                    _exchange.UnslotAllItems();
                // A user selection made after native completion belongs to the user.
                if (!_exchange.HasItemsSlotted)
                {
                    _exchange.CloseExchange();
                    if (_oldTab != _targetTab)
                        SwitchTab(_oldTab);
                }
            }
            _opened = false;
        }
    }
}

#if BONGO_STRIPPED_CORELIB
namespace System.Runtime.InteropServices
{
    [AttributeUsage(AttributeTargets.Class)]
    internal sealed class StructLayoutAttribute : Attribute
    {
        public StructLayoutAttribute(LayoutKind layoutKind) { }
    }
}
#endif
