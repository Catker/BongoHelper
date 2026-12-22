using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Text;
using BongoCat;
using BongoCat.Achievements;
using BongoCat.Emotes;
using BongoCat.Multiplayer;
using Heathen.SteamworksIntegration;
using Heathen.SteamworksIntegration.API;
using TMPro;
using UnityEngine;
using UnityEngine.Events;
using UnityEngine.UI;

[assembly: System.Runtime.CompilerServices.RuntimeCompatibility]

namespace BongoHelper
{
    [StructLayout(LayoutKind.Sequential)]
    public sealed class ConsumableLockV1
    {
        public const int MaxLockedIds = 128;
        private const int DummyItemId = -1;

        public static ConsumableLockV1 Instance;
        private static GCHandle _instancePin;
        private static GCHandle _lockedIdsPin;
        private static readonly GCHandle[] CatalogPins = new GCHandle[4];
        private static int _catalogPinCursor;

        // Shared pinned state read/written by Python.
        public volatile int Active;
        public volatile int LockAll;
        public volatile int LockedCount;
        public volatile int ConfigVersion;
        public volatile int ShutdownRequested;
        public volatile int Serial;
        public volatile int HookedEntries;
        public volatile int ProtectedCount;
        public volatile int LastProtectedId;
        public volatile int LastProtectedSeq;
        public volatile int InventoryReady;
        public volatile int WatcherRunning;

        public static int[] LockedIds = new int[MaxLockedIds];
        public static byte[] CatalogUtf8 = new byte[0];
        public static string Message = string.Empty;

        private static readonly BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
        private static readonly BindingFlags StaticPrivate = BindingFlags.Static | BindingFlags.NonPublic;

        private static readonly FieldInfo DonutEntriesField =
            typeof(EmoteDonut).GetField("_entries", Private);
        private static readonly FieldInfo DonutSpawnerField =
            typeof(EmoteDonut).GetField("emoteSpawner", Private);
        private static readonly FieldInfo EntrySpawnerField =
            typeof(EmoteDonutEntry).GetField("_emoteSpawner", Private);
        private static readonly FieldInfo EntryItemAmountField =
            typeof(EmoteDonutEntry).GetField("itemAmount", Private);
        private static readonly FieldInfo AimerItemField =
            typeof(SnowballAimer).GetField("_item", Private);
        private static readonly FieldInfo AimerSourceField =
            typeof(SnowballAimer).GetField("_source", Private);
        private static readonly MethodInfo AimerEndAimMethod =
            typeof(SnowballAimer).GetMethod("EndAim", Private);
        private static readonly FieldInfo ItemIndexField =
            typeof(Inventory.Client).GetField("_itemIndex", StaticPrivate);

        private static readonly FieldInfo EventPersistentCallsField =
            typeof(UnityEventBase).GetField("m_PersistentCalls", Private);

        private sealed class HookedEntry
        {
            public EmoteDonutEntry Entry;
            public Button Button;
            public Button.ButtonClickedEvent OriginalEvent;
            public Button.ButtonClickedEvent WrappedEvent;
        }

        private static readonly Dictionary<EmoteDonutEntry, HookedEntry> Hooks =
            new Dictionary<EmoteDonutEntry, HookedEntry>();

        private static GameObject _dummyGo;
        private static EmoteDonutEntry _dummyEntry;
        private static SteamItemRuntime _dummySteamItem;
        private static EmoteDonutEntry _aimRealSource;
        private static int _aimItemId;

        private static int _watchGeneration;
        private static MonoBehaviour _watchHost;
        private static bool _inventorySubscribed;
        private static bool _catalogDirty;
        private static string _lastCatalogText;
        private static float _lastCatalogScanTime = -100f;

        private static readonly UnityAction OnInventoryChangedAction = MarkCatalogDirty;

        public static void Initialize()
        {
            if (Instance != null)
                return;
            if (LockedIds == null || LockedIds.Length < MaxLockedIds)
                LockedIds = new int[MaxLockedIds];
            _lockedIdsPin = GCHandle.Alloc(LockedIds, GCHandleType.Pinned);
            ConsumableLockV1 instance = new ConsumableLockV1();
            _instancePin = GCHandle.Alloc(instance, GCHandleType.Pinned);
            PublishStateLocked(instance, new byte[0]);
            Instance = instance;
        }

        private static void MarkCatalogDirty()
        {
            _catalogDirty = true;
        }

        /// <summary>
        /// Unity main-thread entry invoked via the dispatcher to start or resync locking.
        /// </summary>
        public void Sync()
        {
            try
            {
                if (ShutdownRequested != 0 || Active == 0)
                {
                    PerformShutdown();
                    return;
                }

                Message = string.Empty;
                _catalogDirty = true;
                SyncDonutEntries();
                SyncSnowballAimer();
                DrainDummyConsumes();
                RefreshCatalog(true);
                StartWatcherIfNeeded();
            }
            catch (Exception error)
            {
                Message = error.GetType().Name + ": " + error.Message;
                BumpSerial();
            }
        }

        private static MonoBehaviour FindWatcherHost()
        {
            MonoBehaviour[] candidates = new MonoBehaviour[]
            {
                EmoteDonut.Instance,
                CatInventory.Instance,
                Cat.Instance,
                SteamMultiplayer.Instance,
            };
            for (int i = 0; i < candidates.Length; ++i)
            {
                MonoBehaviour candidate = candidates[i];
                if (candidate != null && candidate.isActiveAndEnabled)
                    return candidate;
            }
            return null;
        }

        private void StartWatcherIfNeeded()
        {
            MonoBehaviour host = FindWatcherHost();
            if (host == null)
            {
                WatcherRunning = 0;
                return;
            }
            if (WatcherRunning != 0 && _watchHost == host)
                return;

            int generation = ++_watchGeneration;
            _watchHost = host;
            WatcherRunning = 1;
            SubscribeInventoryEvent();
            host.StartCoroutine(WatchLoop(generation, host));
        }

        private static void SubscribeInventoryEvent()
        {
            if (_inventorySubscribed)
                return;
            try
            {
                CatInventory.OnInventoryChanged.AddListener(OnInventoryChangedAction);
                _inventorySubscribed = true;
            }
            catch
            {
            }
        }

        private static void UnsubscribeInventoryEvent()
        {
            if (!_inventorySubscribed)
                return;
            try
            {
                CatInventory.OnInventoryChanged.RemoveListener(OnInventoryChangedAction);
            }
            catch
            {
            }
            _inventorySubscribed = false;
        }

        private IEnumerator WatchLoop(int generation, MonoBehaviour host)
        {
            int seenConfigVersion = ConfigVersion;
            try
            {
                while (generation == _watchGeneration)
                {
                    if (ShutdownRequested != 0 || Active == 0)
                    {
                        PerformShutdown();
                        yield break;
                    }
                    if (host == null || !host.isActiveAndEnabled)
                    {
                        yield break;
                    }

                    try
                    {
                        int currentConfigVersion = ConfigVersion;
                        bool configChanged = currentConfigVersion != seenConfigVersion;
                        if (configChanged)
                        {
                            seenConfigVersion = currentConfigVersion;
                            _catalogDirty = true;
                        }

                        DrainDummyConsumes();
                        SyncDonutEntries();
                        SyncSnowballAimer();

                        float now = Time.realtimeSinceStartup;
                        if (_catalogDirty || now - _lastCatalogScanTime >= 0.45f)
                        {
                            RefreshCatalog(false);
                        }
                    }
                    catch (Exception error)
                    {
                        Message = error.GetType().Name + ": " + error.Message;
                        BumpSerial();
                    }

                    yield return null;
                }
            }
            finally
            {
                if (generation == _watchGeneration)
                {
                    WatcherRunning = 0;
                    _watchHost = null;
                    UnsubscribeInventoryEvent();
                }
            }
        }

        private void PerformShutdown()
        {
            ++_watchGeneration;
            _watchHost = null;
            WatcherRunning = 0;
            UnsubscribeInventoryEvent();

            try
            {
                DrainDummyConsumes();
            }
            catch
            {
            }

            try
            {
                RestoreSnowballAimerIfProxied();
            }
            catch
            {
            }

            try
            {
                UnhookAllEntries();
            }
            catch
            {
            }

            try
            {
                DestroyDummyEntry();
            }
            catch
            {
            }

            try
            {
                CleanupDummyItemIndex();
            }
            catch
            {
            }

            _aimRealSource = null;
            _aimItemId = 0;
            HookedEntries = 0;
            BumpSerial();
        }

        private bool IsItemLocked(int itemId)
        {
            if (Active == 0 || ShutdownRequested != 0 || itemId <= 0)
                return false;
            if (LockAll != 0)
                return true;
            int[] ids = LockedIds;
            if (ids == null)
                return false;
            int count = LockedCount;
            if (count <= 0)
                return false;
            if (count > ids.Length)
                count = ids.Length;
            for (int i = 0; i < count; ++i)
            {
                if (ids[i] == itemId)
                    return true;
            }
            return false;
        }

        private void RecordProtected(int itemId, int delta)
        {
            if (delta <= 0)
                return;
            ProtectedCount = ProtectedCount + delta;
            if (itemId > 0)
                LastProtectedId = itemId;
            LastProtectedSeq = LastProtectedSeq + 1;
            BumpSerial();
        }

        private void DrainDummyConsumes()
        {
            if (_dummySteamItem == null)
                return;
            int consumed = _dummySteamItem.Consumed;
            if (consumed > 0)
            {
                _dummySteamItem.Consumed = 0;
                CleanupDummyItemIndex();
                RecordProtected(_aimItemId, consumed);
            }
        }

        private static EmoteDonutEntry EnsureDummyEntry()
        {
            if (_dummyEntry != null && _dummySteamItem != null && _dummyGo != null)
                return _dummyEntry;

            DestroyDummyEntry();

            GameObject go = new GameObject("__BongoHelperConsumableProxy");
            go.hideFlags = HideFlags.HideAndDontSave;
            go.SetActive(false);

            TextMeshProUGUI tmp = go.AddComponent<TextMeshProUGUI>();
            tmp.text = "1";

            EmoteDonutEntry entry = go.AddComponent<EmoteDonutEntry>();
            SteamItemRuntime dummyItem =
                (SteamItemRuntime)FormatterServices.GetUninitializedObject(typeof(SteamItemRuntime));
            dummyItem.RuntimeData = new ItemData { id = DummyItemId };
            dummyItem.ItemSlot = "emote";
            dummyItem.Consumed = 0;
            dummyItem.OnItemUpdated = null;

            entry.SteamItem = dummyItem;
            if (EntryItemAmountField != null)
                EntryItemAmountField.SetValue(entry, tmp);

            _dummyGo = go;
            _dummyEntry = entry;
            _dummySteamItem = dummyItem;
            return entry;
        }

        private static void DestroyDummyEntry()
        {
            if (_dummyGo != null)
            {
                try
                {
                    UnityEngine.Object.Destroy(_dummyGo);
                }
                catch
                {
                }
            }
            _dummyGo = null;
            _dummyEntry = null;
            _dummySteamItem = null;
        }

        private static void CleanupDummyItemIndex()
        {
            if (ItemIndexField == null)
                return;
            try
            {
                Dictionary<ItemData, List<ItemDetail>> index =
                    ItemIndexField.GetValue(null) as Dictionary<ItemData, List<ItemDetail>>;
                if (index != null)
                    index.Remove(new ItemData { id = DummyItemId });
            }
            catch
            {
            }
        }

        private static List<EmoteDonutEntry> CurrentDonutEntries()
        {
            EmoteDonut donut = EmoteDonut.Instance;
            if (donut == null || DonutEntriesField == null)
                return null;
            return DonutEntriesField.GetValue(donut) as List<EmoteDonutEntry>;
        }

        private static EmoteDonutEntry FindLiveEntryForItem(SteamItemRuntime item)
        {
            if (item == null)
                return null;
            List<EmoteDonutEntry> entries = CurrentDonutEntries();
            if (entries == null)
                return null;
            for (int i = 0; i < entries.Count; ++i)
            {
                EmoteDonutEntry entry = entries[i];
                if (entry != null && entry.SteamItem != null && entry.SteamItem.Id == item.Id)
                    return entry;
            }
            return null;
        }

        private void SyncSnowballAimer()
        {
            SnowballAimer aimer = SnowballAimer.Instance;
            if (aimer == null || AimerItemField == null || AimerSourceField == null)
            {
                _aimRealSource = null;
                _aimItemId = 0;
                return;
            }
            if (!aimer.IsAiming)
            {
                _aimRealSource = null;
                _aimItemId = 0;
                return;
            }

            SteamItemRuntime item = AimerItemField.GetValue(aimer) as SteamItemRuntime;
            EmoteDonutEntry source = AimerSourceField.GetValue(aimer) as EmoteDonutEntry;

            if (source != null && source != _dummyEntry)
                _aimRealSource = source;

            if (item == null || !item.IsConsumable)
                return;

            _aimItemId = item.Id;
            if (IsItemLocked(item.Id))
            {
                if (source != _dummyEntry)
                {
                    EmoteDonutEntry proxy = EnsureDummyEntry();
                    if (proxy != null)
                        AimerSourceField.SetValue(aimer, proxy);
                }
            }
            else if (_dummyEntry != null && source == _dummyEntry)
            {
                RestoreSnowballAimerIfProxied();
            }
        }

        private static void RestoreSnowballAimerIfProxied()
        {
            SnowballAimer aimer = SnowballAimer.Instance;
            if (aimer == null || !aimer.IsAiming || AimerSourceField == null || _dummyEntry == null)
                return;
            EmoteDonutEntry source = AimerSourceField.GetValue(aimer) as EmoteDonutEntry;
            if (source != _dummyEntry)
                return;

            SteamItemRuntime item = AimerItemField != null
                ? AimerItemField.GetValue(aimer) as SteamItemRuntime
                : null;
            EmoteDonutEntry real = (_aimRealSource != null && _aimRealSource.SteamItem != null
                && item != null && _aimRealSource.SteamItem.Id == item.Id)
                ? _aimRealSource
                : FindLiveEntryForItem(item);

            if (real != null)
            {
                AimerSourceField.SetValue(aimer, real);
            }
            else if (AimerEndAimMethod != null)
            {
                AimerEndAimMethod.Invoke(aimer, null);
            }
        }

        private void SyncDonutEntries()
        {
            List<EmoteDonutEntry> liveEntries = CurrentDonutEntries();
            HashSet<EmoteDonutEntry> activeSet = new HashSet<EmoteDonutEntry>();

            if (liveEntries != null)
            {
                for (int i = 0; i < liveEntries.Count; ++i)
                {
                    EmoteDonutEntry entry = liveEntries[i];
                    if (entry == null || entry.SteamItem == null || !entry.SteamItem.IsConsumable)
                        continue;
                    activeSet.Add(entry);
                    HookEntryIfNeeded(entry);
                }
            }

            if (Hooks.Count > 0)
            {
                List<EmoteDonutEntry> stale = null;
                foreach (KeyValuePair<EmoteDonutEntry, HookedEntry> pair in Hooks)
                {
                    if (pair.Key == null || !activeSet.Contains(pair.Key))
                    {
                        if (stale == null)
                            stale = new List<EmoteDonutEntry>();
                        stale.Add(pair.Key);
                    }
                }
                if (stale != null)
                {
                    for (int i = 0; i < stale.Count; ++i)
                    {
                        HookedEntry hook;
                        if (Hooks.TryGetValue(stale[i], out hook))
                        {
                            UnhookEntry(hook);
                            Hooks.Remove(stale[i]);
                        }
                    }
                }
            }

            HookedEntries = Hooks.Count;
        }

        private void HookEntryIfNeeded(EmoteDonutEntry entry)
        {
            HookedEntry existing;
            if (Hooks.TryGetValue(entry, out existing))
            {
                if (existing.Button != null)
                {
                    if (!object.ReferenceEquals(existing.Button.onClick, existing.WrappedEvent))
                    {
                        existing.OriginalEvent = existing.Button.onClick;
                        existing.Button.onClick = existing.WrappedEvent;
                    }
                    return;
                }
                Hooks.Remove(entry);
            }

            Button button = FindEntryButton(entry);
            if (button == null || button.onClick == null)
                return;

            HookedEntry hook = new HookedEntry();
            hook.Entry = entry;
            hook.Button = button;
            hook.OriginalEvent = button.onClick;

            Button.ButtonClickedEvent wrapped = new Button.ButtonClickedEvent();
            wrapped.AddListener(delegate { HandleEntryClick(hook); });
            hook.WrappedEvent = wrapped;

            button.onClick = wrapped;
            Hooks[entry] = hook;
        }

        private static void UnhookEntry(HookedEntry hook)
        {
            if (hook == null || hook.Button == null)
                return;
            if (hook.OriginalEvent != null
                && object.ReferenceEquals(hook.Button.onClick, hook.WrappedEvent))
            {
                hook.Button.onClick = hook.OriginalEvent;
            }
        }

        private static void UnhookAllEntries()
        {
            foreach (KeyValuePair<EmoteDonutEntry, HookedEntry> pair in Hooks)
            {
                UnhookEntry(pair.Value);
            }
            Hooks.Clear();
        }

        private static Button FindEntryButton(EmoteDonutEntry entry)
        {
            Button[] buttons = entry.GetComponentsInChildren<Button>(true);
            if (buttons == null || buttons.Length == 0)
                return null;
            if (buttons.Length == 1)
                return buttons[0];
            for (int i = 0; i < buttons.Length; ++i)
            {
                if (ButtonTargetsSpawnEmote(buttons[i], entry))
                    return buttons[i];
            }
            Button direct = entry.GetComponent<Button>();
            return direct != null ? direct : buttons[0];
        }

        private static bool ButtonTargetsSpawnEmote(Button button, EmoteDonutEntry entry)
        {
            if (button == null || button.onClick == null || EventPersistentCallsField == null)
                return false;
            try
            {
                object group = EventPersistentCallsField.GetValue(button.onClick);
                if (group == null)
                    return false;
                FieldInfo callsField = group.GetType().GetField("m_Calls", Private);
                IList calls = callsField != null ? callsField.GetValue(group) as IList : null;
                if (calls == null)
                    return false;
                for (int i = 0; i < calls.Count; ++i)
                {
                    object call = calls[i];
                    if (call == null)
                        continue;
                    Type callType = call.GetType();
                    FieldInfo targetField = callType.GetField("m_Target", Private);
                    FieldInfo methodField = callType.GetField("m_MethodName", Private);
                    object target = targetField != null ? targetField.GetValue(call) : null;
                    string methodName = methodField != null ? methodField.GetValue(call) as string : null;
                    if (object.ReferenceEquals(target, entry)
                        && string.Equals(methodName, "SpawnEmoteParticle", StringComparison.Ordinal))
                    {
                        return true;
                    }
                }
            }
            catch
            {
            }
            return false;
        }

        private void HandleEntryClick(HookedEntry hook)
        {
            EmoteDonutEntry entry = hook != null ? hook.Entry : null;
            if (entry == null || entry.SteamItem == null)
            {
                InvokeOriginal(hook);
                return;
            }

            SteamItemRuntime item = entry.SteamItem;
            if (Active == 0 || ShutdownRequested != 0 || !item.IsConsumable || !IsItemLocked(item.Id))
            {
                InvokeOriginal(hook);
                return;
            }

            EmoteSpawner spawner = EntrySpawnerField != null
                ? EntrySpawnerField.GetValue(entry) as EmoteSpawner
                : null;
            if (spawner == null)
            {
                InvokeOriginal(hook);
                return;
            }

            EmoteBehaviorOverride behavior = spawner.GetBehaviorOverride(item.Id);
            if (behavior == EmoteBehaviorOverride.Snowball)
            {
                if (SnowballAimer.Instance == null)
                {
                    InvokeOriginal(hook);
                    return;
                }
                EmoteDonutEntry proxy = EnsureDummyEntry();
                if (proxy == null)
                {
                    InvokeOriginal(hook);
                    return;
                }
                _aimRealSource = entry;
                _aimItemId = item.Id;
                SnowballAimer.Instance.BeginAim(item, proxy);
                return;
            }

            // Non-snowball consumables (e.g. Rocket / Fireworks): play VFX, sync multiplayer, skip Consume().
            spawner.SpawnEmoteParticle(item);
            SteamMultiplayer.SendEmote(item);
            AchievementStats.IncrementEmotesUsed();
            RecordProtected(item.Id, 1);
        }

        private static void InvokeOriginal(HookedEntry hook)
        {
            if (hook != null && hook.OriginalEvent != null)
                hook.OriginalEvent.Invoke();
        }

        private void RefreshCatalog(bool forcePublish)
        {
            _lastCatalogScanTime = Time.realtimeSinceStartup;
            _catalogDirty = false;

            CatInventory inv = CatInventory.Instance;
            bool ready = inv != null && inv.IsInitialized && !inv.FetchingItems;
            InventoryReady = ready ? 1 : 0;

            EmoteSpawner spawner = null;
            if (EmoteDonut.Instance != null && DonutSpawnerField != null)
                spawner = DonutSpawnerField.GetValue(EmoteDonut.Instance) as EmoteSpawner;

            List<SteamItemRuntime> items = inv != null ? inv.Items : null;
            StringBuilder sb = new StringBuilder(256);
            if (items != null)
            {
                for (int i = 0; i < items.Count; ++i)
                {
                    SteamItemRuntime item = items[i];
                    if (item == null || !item.IsConsumable)
                        continue;
                    if (sb.Length > 0)
                        sb.Append('\n');
                    long qty = 0L;
                    try
                    {
                        qty = Math.Max(0L, item.DisplayedItemAmount);
                    }
                    catch
                    {
                        qty = 0L;
                    }
                    int behavior = 0;
                    if (spawner != null)
                    {
                        try
                        {
                            behavior = (int)spawner.GetBehaviorOverride(item.Id);
                        }
                        catch
                        {
                            behavior = 0;
                        }
                    }
                    sb.Append(item.Id).Append('\t');
                    sb.Append(qty).Append('\t');
                    sb.Append(item.IsEquipped ? '1' : '0').Append('\t');
                    sb.Append(behavior).Append('\t');
                    AppendEscaped(sb, item.ItemName);
                }
            }

            string encodedText = sb.ToString();
            if (!forcePublish && string.Equals(encodedText, _lastCatalogText, StringComparison.Ordinal))
                return;

            _lastCatalogText = encodedText;
            byte[] bytes = encodedText.Length > 0
                ? Encoding.UTF8.GetBytes(encodedText)
                : new byte[0];
            PublishStateLocked(this, bytes);
        }

        private void BumpSerial()
        {
            int baseSerial = Serial;
            if ((baseSerial & 1) != 0)
                ++baseSerial;
            Serial = baseSerial + 2;
        }

        private static void PublishStateLocked(ConsumableLockV1 instance, byte[] bytes)
        {
            byte[] payload = bytes ?? new byte[0];
            GCHandle nextPin = GCHandle.Alloc(payload, GCHandleType.Pinned);
            int slot = _catalogPinCursor;
            _catalogPinCursor = (_catalogPinCursor + 1) % CatalogPins.Length;
            GCHandle oldPin = CatalogPins[slot];
            CatalogPins[slot] = nextPin;

            int baseSerial = instance.Serial;
            if ((baseSerial & 1) != 0)
                ++baseSerial;
            instance.Serial = baseSerial + 1;
            CatalogUtf8 = payload;
            instance.Serial = baseSerial + 2;

            if (oldPin.IsAllocated)
                oldPin.Free();
        }

        private static void AppendEscaped(StringBuilder sb, string value)
        {
            if (string.IsNullOrEmpty(value))
                return;
            for (int i = 0; i < value.Length; ++i)
            {
                char ch = value[i];
                if (ch == '\\')
                    sb.Append("\\\\");
                else if (ch == '\t')
                    sb.Append("\\t");
                else if (ch == '\r')
                    sb.Append("\\r");
                else if (ch == '\n')
                    sb.Append("\\n");
                else if (ch != '\0')
                    sb.Append(ch);
            }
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
