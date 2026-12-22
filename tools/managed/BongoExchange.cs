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
    public sealed class DuplicateExchangeV4
    {
        // Terminal states are published after their inventory evidence and UI cleanup.
        public const int Idle = 0, Pending = 1, Success = 2, Blocked = 3, Failed = 4, Unknown = 5;
        public static DuplicateExchangeV4 Instance;
        private static GCHandle _pin;
        public volatile int State;
        public int Serial, Completed, CosmeticSpare, EmoteSpare, OutputId, Submitted;
        public int OutputOwnedBefore = -1;
        public static string Message = string.Empty;
        public static string OutputName = string.Empty;

        public delegate int[] DefinitionIdsProvider();
        internal static DefinitionIdsProvider DefinitionIdsOverride;

        private static readonly BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
        private static readonly FieldInfo BusyField = typeof(ItemExchange).GetField("_isExchanging", Private);
        private static readonly FieldInfo TabField = typeof(ItemExchange).GetField("_currentCategoryTabIndex", Private);
        private static readonly FieldInfo RecipesField = typeof(ItemExchange).GetField("_exchanges", Private);
        private static readonly FieldInfo SlotsField = typeof(ItemExchange).GetField("_exchangeSlots", Private);
        private static readonly FieldInfo PossibleField = typeof(ItemExchange).GetField("_possibleExchanges", Private);
        private static readonly FieldInfo GeneratorTagField = typeof(SteamGenerator).GetField("_tagWithValue", Private);
        private static readonly FieldInfo GeneratorEntriesField = typeof(SteamGenerator).GetField("_bundleEntries", Private);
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
            if (BusyField == null || TabField == null || RecipesField == null
                || SlotsField == null || PossibleField == null)
                throw new MissingFieldException("Native item exchange layout is unavailable.");
            DuplicateExchangeV4 receiver = new DuplicateExchangeV4();
            _pin = GCHandle.Alloc(receiver, GCHandleType.Pinned);
            Instance = receiver;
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

        private static bool EmoteGroup(SteamItemRuntime item)
        {
            return item.IsEmote || item.IsUiTheme;
        }

        private static bool Eligible(SteamItemRuntime item)
        {
            int quality = (int)item.QualityCategory;
            return quality >= 0 && quality <= 3 && !item.IsConsumable
                && (item.IsCosmetic || EmoteGroup(item))
                && (!_exchange.ExcludeEventItems || !item.IsEventItem)
                && (_exchange.AllowFavoriteItems || !item.IsFavorite)
                && item.CurrentlyInExchangeSlot == 0;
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
                        || (EmoteGroup(item) ? 1 : 0) != group)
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
                foreach (SteamItemRuntime item in _inventory.Items)
                    if (item.CurrentlyInExchangeSlot != 0)
                    {
                        Message = "reserved_items";
                        State = Blocked;
                        return;
                    }
                int cosmeticSpare, emoteSpare;
                List<SteamTagExchange> recipes = (List<SteamTagExchange>)RecipesField.GetValue(_exchange);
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
                        && (EmoteGroup(item) ? 1 : 0) == group)
                        _outputs[item] = Quantity(item);
                _oldTab = (int)TabField.GetValue(_exchange);
                _targetTab = group == 0 ? 0 : 3;
                _opened = true;
                _exchange.OpenExchange();
                _inventory.Tabs.OpenTab(_targetTab);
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
            return (_exchange.AllowFavoriteItems || !item.IsFavorite)
                && (!_exchange.ExcludeEventItems || !item.IsEventItem);
        }

        private static void ValidateSlots(List<SteamItemRuntime> plan)
        {
            List<ExchangeSlot> slots = (List<ExchangeSlot>)SlotsField.GetValue(_exchange);
            if (slots.Count != 10 || (int)PossibleField.GetValue(_exchange) != 1 || Busy())
                throw new InvalidOperationException("Native exchange did not prepare exactly one batch.");
            Dictionary<SteamItemRuntime, int> actual = new Dictionary<SteamItemRuntime, int>();
            foreach (ExchangeSlot slot in slots)
            {
                SteamItemRuntime item = slot.ItemSlotted;
                if (item == null || slot.SlottedAmount != 1
                    || item.QualityCategoryWithInfo != plan[0].QualityCategoryWithInfo)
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
            if (_exchange.IsVisible && (int)TabField.GetValue(_exchange) == _targetTab)
            {
                if (!_submitted)
                    _exchange.UnslotAllItems();
                // A user selection made after native completion belongs to the user.
                if (!_exchange.HasItemsSlotted)
                {
                    _exchange.CloseExchange();
                    _inventory.Tabs.OpenTab(_oldTab);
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
