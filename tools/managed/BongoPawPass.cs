using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using BongoCat;
using BongoCat.Achievements;
using BongoCat.PawPass;
using BongoCat.SteamJsonParser;
using Heathen.SteamworksIntegration;
using Heathen.SteamworksIntegration.API;
using Steam;
using UnityEngine;
using UnityEngine.Events;

[assembly: System.Runtime.CompilerServices.RuntimeCompatibility]

namespace BongoHelper
{
    [StructLayout(LayoutKind.Sequential)]
    public sealed class PawPassAutoV1
    {
        public const int StateIdle = 0;
        public const int StatePending = 1;
        public const int StateClaimed = 2;
        public const int StateBlocked = 3;
        public const int StateFailed = 4;
        public const int StateUnknown = 5;

        private const float ClaimTimeoutSeconds = 30f;
        private const float PromoCheckIntervalSeconds = 180f;
        private const float ActivePollIntervalSeconds = 0.5f;
        private const float StoreStatsMinIntervalSeconds = 5f;

        public static PawPassAutoV1 Instance;
        private static GCHandle _instancePin;
        private static readonly GCHandle[] SnapshotPins = new GCHandle[4];
        private static int _snapshotPinCursor;

        // Control fields written by Python.
        public volatile int Active;
        public volatile int ShutdownRequested;
        public volatile int ClaimRequestSeq;
        public volatile int RefreshRequestSeq;

        // Shared state read by Python under the Serial seqlock.
        public volatile int Serial;
        public volatile int State;
        public volatile int Ready;
        public volatile int WatcherRunning;
        public volatile int HandledClaimSeq;
        public volatile int HandledRefreshSeq;
        public volatile int ClaimedCount;
        public volatile int LastClaimedMilestone;
        public volatile int LastClaimedPremium;
        public volatile int LastClaimedRewardId;
        public volatile int LastClaimedQuantity;
        public volatile int ClaimSeq;

        public static byte[] PassesUtf8 = new byte[0];
        public static string LastClaimedSeason = string.Empty;
        public static string LastClaimedReward = string.Empty;
        public static string Message = string.Empty;

        private static readonly BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
        private static readonly BindingFlags AnyInstance =
            BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        private static readonly BindingFlags AnyStatic =
            BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;

        private static readonly FieldInfo ManagerClaimingAllField =
            typeof(PawPassManager).GetField("_isClaimingAll", Private);
        private static readonly FieldInfo ManagerPendingUnlockField =
            typeof(PawPassManager).GetField("_pendingUnlock", Private);
        private static readonly FieldInfo ExchangeBusyField =
            typeof(ItemExchange).GetField("_isExchanging", Private);
        private static readonly Type TrashCanType =
            typeof(PawPassManager).Assembly.GetType("Steam.TrashCan");
        private static readonly FieldInfo TrashCanInstanceField =
            TrashCanType == null ? null : TrashCanType.GetField("Instance", AnyStatic);
        private static readonly FieldInfo TrashCanInModeField =
            TrashCanType == null ? null : TrashCanType.GetField("InTrashMode", AnyInstance);

        private static int _watchGeneration;
        private static MonoBehaviour _watchHost;
        private static bool _inventorySubscribed;
        private static bool _snapshotDirty;
        private static string _lastSnapshotText;
        private static float _lastScanTime = -100f;
        private static float _lastPromoCheckTime = -1000f;
        private static float _lastStoreStatsTime = -100f;

        private static bool _claimInFlight;
        private static int _claimTokenId;
        private static int _activeClaimSeq;
        private static float _claimStartedTime;
        private static PawPassEntity _claimPass;
        private static PawPassMilestone _claimMilestone;
        private static int _claimIndex;
        private static bool _claimPremium;

        private static readonly Dictionary<string, int> LastSeenTaps =
            new Dictionary<string, int>(StringComparer.Ordinal);

        private static readonly UnityAction OnInventoryChangedAction = MarkSnapshotDirty;

        public static void Initialize()
        {
            if (Instance != null)
                return;
            PawPassAutoV1 instance = new PawPassAutoV1();
            _instancePin = GCHandle.Alloc(instance, GCHandleType.Pinned);
            PublishStateLocked(instance, new byte[0]);
            Instance = instance;
        }

        private static void MarkSnapshotDirty()
        {
            _snapshotDirty = true;
        }

        /// <summary>
        /// Unity main-thread entry invoked via trampoline to start or resync the watcher.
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
                _snapshotDirty = true;
                EnsureActivePassReady();
                RefreshSnapshot(true, RefreshRequestSeq);
                StartWatcherIfNeeded();
            }
            catch (Exception error)
            {
                Message = error.GetType().Name + ": " + error.Message;
                BumpSerial();
            }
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

        private static MonoBehaviour FindWatcherHost()
        {
            MonoBehaviour[] candidates = new MonoBehaviour[]
            {
                PawPassManager.Instance,
                CatInventory.Instance,
                Cat.Instance,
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
                        float now = Time.realtimeSinceStartup;

                        if (_claimInFlight && now - _claimStartedTime >= ClaimTimeoutSeconds)
                        {
                            HandleClaimTimeout();
                        }

                        int refreshReq = RefreshRequestSeq;
                        bool wantRefresh = refreshReq != HandledRefreshSeq;
                        if (wantRefresh)
                        {
                            EnsureActivePassReady();
                            RefreshSnapshot(true, refreshReq);
                        }

                        int claimReq = ClaimRequestSeq;
                        if (!_claimInFlight && claimReq != HandledClaimSeq)
                        {
                            TryStartClaim(claimReq);
                        }

                        if (_snapshotDirty || now - _lastScanTime >= ActivePollIntervalSeconds)
                        {
                            EnsureActivePassReady();
                            MaybeRequestNewSeasonPromo(now);
                            RefreshSnapshot(false, HandledRefreshSeq);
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
            BumpSerial();
        }

        private static bool IsGameReady(out PawPassManager mgr, out CatInventory inv)
        {
            mgr = PawPassManager.Instance;
            inv = CatInventory.Instance;
            return IsUnityAlive(mgr)
                && mgr.IsInitialized
                && IsUnityAlive(inv)
                && inv.IsInitialized
                && !inv.FetchingItems
                && StatsInitializer.Initialized;
        }

        private static string CheckUserBusy(PawPassManager mgr)
        {
            if (ManagerClaimingAllField != null && (bool)ManagerClaimingAllField.GetValue(mgr))
                return "user_claiming";
            if (ManagerPendingUnlockField != null && IsUnityAlive(ManagerPendingUnlockField.GetValue(mgr)))
                return "pending_unlock";
            ItemExchange exchange = ItemExchange.Instance;
            if (IsUnityAlive(exchange))
            {
                if ((ExchangeBusyField != null && (bool)ExchangeBusyField.GetValue(exchange))
                    || exchange.HasItemsSlotted)
                    return "user_exchange";
            }
            if (TrashCanInstanceField != null && TrashCanInModeField != null)
            {
                object trashCan = TrashCanInstanceField.GetValue(null);
                if (IsUnityAlive(trashCan) && (bool)TrashCanInModeField.GetValue(trashCan))
                    return "user_trash";
            }
            return null;
        }

        private static bool PassHasLockedEligible(PawPassEntity pass)
        {
            if (!IsUnityAlive(pass) || !pass.HasStarted || !pass.IsJoined)
                return false;
            int total = pass.TotalMilestones;
            int tpm = pass.RequiredTapsPerMilestone;
            if (total <= 0 || tpm <= 0)
                return false;
            int taps = PawPassManager.TapsFor(pass);
            for (int i = 0; i < total; ++i)
            {
                if (taps >= (i + 1) * tpm)
                    continue;
                if (pass.HasFreePass && i < pass.FreePassMilestones.Count)
                {
                    PawPassMilestone m = pass.FreePassMilestones[i];
                    if (m != null && m.ClaimToken != null && m.IsUnclaimed)
                        return true;
                }
                if (pass.HasPremiumPass && i < pass.PremiumPassMilestones.Count)
                {
                    PawPassMilestone m = pass.PremiumPassMilestones[i];
                    if (m != null && m.ClaimToken != null && m.IsUnclaimed)
                        return true;
                }
            }
            return false;
        }

        private static void EnsureActivePassReady()
        {
            PawPassManager mgr;
            CatInventory inv;
            if (!IsGameReady(out mgr, out inv))
                return;

            try
            {
                mgr.ResolveActivePass();
            }
            catch
            {
            }

            // If ActivePass is null or an unjoined season, switch to the newest joined pass that still needs taps.
            PawPassEntity active = mgr.ActivePass;
            if (IsUnityAlive(active) && active.IsJoined && PassHasLockedEligible(active))
                return;

            List<PawPassEntity> playable = mgr.PlayablePasses;
            if (playable == null)
                return;
            for (int i = playable.Count - 1; i >= 0; --i)
            {
                PawPassEntity pass = playable[i];
                if (IsUnityAlive(pass) && pass.IsJoined && PawPassManager.CanBeActive(pass)
                    && PassHasLockedEligible(pass))
                {
                    if (!object.ReferenceEquals(pass, active))
                    {
                        try
                        {
                            mgr.SetActivePass(pass);
                        }
                        catch
                        {
                        }
                    }
                    return;
                }
            }
        }

        private static void MaybeRequestNewSeasonPromo(float now)
        {
            if (now - _lastPromoCheckTime < PromoCheckIntervalSeconds)
                return;
            PawPassManager mgr;
            CatInventory inv;
            if (!IsGameReady(out mgr, out inv))
                return;
            List<PawPassEntity> playable = mgr.PlayablePasses;
            if (playable == null)
                return;
            bool hasUnjoinedCurrent = false;
            for (int i = 0; i < playable.Count; ++i)
            {
                PawPassEntity pass = playable[i];
                if (IsUnityAlive(pass) && pass.HasStarted && !pass.IsPast && !pass.IsJoined)
                {
                    hasUnjoinedCurrent = true;
                    break;
                }
            }
            if (!hasUnjoinedCurrent)
                return;

            _lastPromoCheckTime = now;
            try
            {
                Inventory.Client.GrantPromoItems(delegate(InventoryResult res)
                {
                    try
                    {
                        _snapshotDirty = true;
                        CatInventory currentInv = CatInventory.Instance;
                        if (IsUnityAlive(currentInv) && !currentInv.FetchingItems)
                            currentInv.Refresh();
                    }
                    catch
                    {
                    }
                });
            }
            catch
            {
            }
        }

        private static bool FindNextClaimable(PawPassManager mgr, out PawPassEntity targetPass,
            out PawPassMilestone targetMilestone, out int targetIndex, out bool targetPremium,
            out bool anyUnclaimed)
        {
            targetPass = null;
            targetMilestone = null;
            targetIndex = -1;
            targetPremium = false;
            anyUnclaimed = false;

            List<PawPassEntity> playable = mgr.PlayablePasses;
            if (playable == null || playable.Count == 0)
                return false;

            List<PawPassEntity> ordered = new List<PawPassEntity>(playable.Count);
            if (IsUnityAlive(mgr.ActivePass) && mgr.ActivePass.HasStarted && mgr.ActivePass.IsJoined)
                ordered.Add(mgr.ActivePass);
            for (int i = playable.Count - 1; i >= 0; --i)
            {
                PawPassEntity pass = playable[i];
                if (IsUnityAlive(pass) && pass.HasStarted && pass.IsJoined && !ordered.Contains(pass))
                    ordered.Add(pass);
            }

            for (int p = 0; p < ordered.Count; ++p)
            {
                PawPassEntity pass = ordered[p];
                int total = pass.TotalMilestones;
                int tpm = pass.RequiredTapsPerMilestone;
                if (total <= 0 || tpm <= 0)
                    continue;
                int taps = PawPassManager.TapsFor(pass);
                for (int i = 0; i < total; ++i)
                {
                    bool unlocked = taps >= (i + 1) * tpm;
                    for (int track = 0; track < 2; ++track)
                    {
                        bool premium = track == 1;
                        if (premium ? !pass.HasPremiumPass : !pass.HasFreePass)
                            continue;
                        List<PawPassMilestone> list = pass.Milestones(premium);
                        if (list == null || i >= list.Count)
                            continue;
                        PawPassMilestone milestone = list[i];
                        if (milestone == null || milestone.ClaimToken == null || !milestone.IsUnclaimed)
                            continue;
                        anyUnclaimed = true;
                        if (!unlocked)
                            continue;
                        if (milestone.ClaimExchange == null || !milestone.ClaimExchange.CanExchange())
                            continue;
                        targetPass = pass;
                        targetMilestone = milestone;
                        targetIndex = i;
                        targetPremium = premium;
                        return true;
                    }
                }
            }
            return false;
        }

        private void TryStartClaim(int requestSeq)
        {
            PawPassManager mgr;
            CatInventory inv;
            if (!IsGameReady(out mgr, out inv))
            {
                FinishClaimImmediate(requestSeq, StateBlocked, "not_ready");
                return;
            }

            string busyReason = CheckUserBusy(mgr);
            if (busyReason != null)
            {
                FinishClaimImmediate(requestSeq, StateBlocked, busyReason);
                return;
            }

            EnsureActivePassReady();

            PawPassEntity pass;
            PawPassMilestone milestone;
            int index;
            bool premium;
            bool anyUnclaimed;
            if (!FindNextClaimable(mgr, out pass, out milestone, out index, out premium, out anyUnclaimed))
            {
                FinishClaimImmediate(requestSeq, StateBlocked, anyUnclaimed ? "not_enough_taps" : "all_claimed");
                return;
            }

            int tokenId = ++_claimTokenId;
            _claimInFlight = true;
            _activeClaimSeq = requestSeq;
            _claimStartedTime = Time.realtimeSinceStartup;
            _claimPass = pass;
            _claimMilestone = milestone;
            _claimIndex = index;
            _claimPremium = premium;

            UpdateStatusLocked(this, delegate
            {
                State = StatePending;
                Message = "claiming";
            });

            try
            {
                milestone.Claim(delegate(bool success, ItemDetail[] granted)
                {
                    OnClaimCompleted(tokenId, requestSeq, pass, milestone, index, premium, success, granted);
                });
            }
            catch (Exception error)
            {
                if (tokenId == _claimTokenId)
                {
                    _claimInFlight = false;
                    string msg = error.GetType().Name + ": " + error.Message;
                    PublishClaimOutcome(requestSeq, StateUnknown, msg, false,
                        pass.SeasonCode ?? string.Empty, index + 1, premium, 0, 0, string.Empty);
                }
            }
        }

        private void FinishClaimImmediate(int requestSeq, int state, string message)
        {
            byte[] payload = BuildSnapshotBytes(true);
            PublishStateLocked(this, payload, delegate
            {
                State = state;
                Message = message ?? string.Empty;
                HandledClaimSeq = requestSeq;
                ClaimSeq = ClaimSeq + 1;
            });
        }

        private void HandleClaimTimeout()
        {
            int seq = _activeClaimSeq;
            PawPassEntity pass = _claimPass;
            int index = _claimIndex;
            bool premium = _claimPremium;
            ++_claimTokenId;
            _claimInFlight = false;
            _claimPass = null;
            _claimMilestone = null;

            string season = IsUnityAlive(pass) ? (pass.SeasonCode ?? string.Empty) : string.Empty;
            PublishClaimOutcome(seq, StateUnknown, "claim_timeout", false,
                season, index + 1, premium, 0, 0, string.Empty);
        }

        private void OnClaimCompleted(int tokenId, int requestSeq, PawPassEntity pass,
            PawPassMilestone milestone, int index, bool premium, bool success, ItemDetail[] granted)
        {
            int firstRewardId = 0;
            int firstQuantity = 0;
            string rewardName = string.Empty;

            if (success)
            {
                rewardName = ApplyRewardSideEffects(milestone, granted, out firstRewardId, out firstQuantity);
            }

            if (tokenId != _claimTokenId)
            {
                _snapshotDirty = true;
                return;
            }

            _claimInFlight = false;
            _claimPass = null;
            _claimMilestone = null;

            string season = IsUnityAlive(pass) ? (pass.SeasonCode ?? string.Empty) : string.Empty;
            if (success)
            {
                PublishClaimOutcome(requestSeq, StateClaimed, "claimed", true,
                    season, index + 1, premium, firstRewardId, firstQuantity, rewardName);
            }
            else
            {
                bool stillUnclaimed = true;
                try
                {
                    stillUnclaimed = milestone != null && milestone.ClaimToken != null && milestone.IsUnclaimed;
                }
                catch
                {
                    stillUnclaimed = false;
                }
                PublishClaimOutcome(
                    requestSeq,
                    stillUnclaimed ? StateFailed : StateUnknown,
                    stillUnclaimed ? "claim_failed" : "claim_uncertain",
                    false,
                    season, index + 1, premium, 0, 0, string.Empty);
            }
        }

        private static string ApplyRewardSideEffects(PawPassMilestone milestone, ItemDetail[] granted,
            out int firstRewardId, out int firstQuantity)
        {
            firstRewardId = 0;
            firstQuantity = 0;
            StringBuilder names = new StringBuilder(64);
            SteamItemIdReference catalog = SteamItemIdReference.Inst;

            if (granted != null && granted.Length > 0)
            {
                for (int i = 0; i < granted.Length; ++i)
                {
                    ItemDetail detail = granted[i];
                    int defId = detail.Definition.id;
                    int qty = detail.Quantity > 0 ? (int)detail.Quantity : 1;
                    if (firstRewardId == 0 && defId > 0)
                    {
                        firstRewardId = defId;
                        firstQuantity = qty;
                    }
                    try
                    {
                        AchievementStats.IncrementItems();
                    }
                    catch
                    {
                    }

                    string label = string.Empty;
                    if (catalog != null)
                    {
                        try
                        {
                            SteamItemRuntime runtimeItem;
                            if (catalog.TryGetItem(defId, out runtimeItem) && runtimeItem != null)
                            {
                                if (runtimeItem.OnItemUpdated != null)
                                    runtimeItem.OnItemUpdated.Invoke();
                                label = runtimeItem.ItemName ?? string.Empty;
                            }
                        }
                        catch
                        {
                        }
                    }
                    if (string.IsNullOrEmpty(label) && milestone != null && milestone.Items != null)
                    {
                        for (int j = 0; j < milestone.Items.Count; ++j)
                        {
                            PawPassMilestoneItem mi = milestone.Items[j];
                            if (mi != null && mi.RewardItem != null && mi.RewardItem.Id == defId)
                            {
                                label = mi.RewardItem.Name ?? string.Empty;
                                break;
                            }
                        }
                    }
                    if (string.IsNullOrEmpty(label) && defId > 0)
                        label = "#" + defId.ToString();
                    if (!string.IsNullOrEmpty(label))
                    {
                        if (names.Length > 0)
                            names.Append(" + ");
                        if (qty > 1)
                            names.Append(qty).Append("x ");
                        names.Append(label);
                    }
                }
            }

            if (names.Length == 0 && milestone != null && milestone.Items != null)
            {
                for (int i = 0; i < milestone.Items.Count; ++i)
                {
                    PawPassMilestoneItem mi = milestone.Items[i];
                    if (mi == null || mi.RewardItem == null)
                        continue;
                    if (firstRewardId == 0 && mi.RewardItem.Id > 0)
                    {
                        firstRewardId = mi.RewardItem.Id;
                        firstQuantity = mi.Amount > 0 ? mi.Amount : 1;
                    }
                    string label = mi.RewardItem.Name ?? ("#" + mi.RewardItem.Id.ToString());
                    if (names.Length > 0)
                        names.Append(" + ");
                    if (mi.Amount > 1)
                        names.Append(mi.Amount).Append("x ");
                    names.Append(label);
                }
            }

            try
            {
                CatInventory inv = CatInventory.Instance;
                if (IsUnityAlive(inv))
                    inv.UpdateVisuals();
            }
            catch
            {
            }
            try
            {
                PawPassManager mgr = PawPassManager.Instance;
                if (IsUnityAlive(mgr))
                {
                    mgr.ResolveActivePass();
                    mgr.Refresh();
                }
            }
            catch
            {
            }
            try
            {
                StatsAndAchievements.Client.StoreStats();
                _lastStoreStatsTime = Time.realtimeSinceStartup;
            }
            catch
            {
            }

            return names.ToString();
        }

        private void PublishClaimOutcome(int requestSeq, int state, string message, bool counted,
            string season, int milestoneNumber, bool premium, int rewardId, int quantity, string rewardName)
        {
            byte[] payload = BuildSnapshotBytes(true);
            PublishStateLocked(this, payload, delegate
            {
                State = state;
                Message = message ?? string.Empty;
                HandledClaimSeq = requestSeq;
                ClaimSeq = ClaimSeq + 1;
                if (counted)
                {
                    ClaimedCount = ClaimedCount + 1;
                    LastClaimedSeason = season ?? string.Empty;
                    LastClaimedMilestone = milestoneNumber;
                    LastClaimedPremium = premium ? 1 : 0;
                    LastClaimedRewardId = rewardId;
                    LastClaimedQuantity = quantity;
                    LastClaimedReward = rewardName ?? string.Empty;
                }
            });
        }

        private void RefreshSnapshot(bool forcePublish, int requestedRefreshSeq)
        {
            _lastScanTime = Time.realtimeSinceStartup;
            _snapshotDirty = false;

            string encoded;
            bool tapsIncreased;
            bool isReady = BuildSnapshotText(out encoded, out tapsIncreased);
            int readyVal = isReady ? 1 : 0;

            if (!isReady)
            {
                if (Ready != 0)
                {
                    UpdateStatusLocked(this, delegate
                    {
                        Ready = 0;
                    });
                }
                return;
            }

            if (tapsIncreased && Time.realtimeSinceStartup - _lastStoreStatsTime >= StoreStatsMinIntervalSeconds)
            {
                try
                {
                    StatsAndAchievements.Client.StoreStats();
                    _lastStoreStatsTime = Time.realtimeSinceStartup;
                }
                catch
                {
                }
            }

            bool seqChanged = requestedRefreshSeq != HandledRefreshSeq;
            bool readyChanged = Ready != readyVal;
            if (!forcePublish && !seqChanged && !readyChanged
                && string.Equals(encoded, _lastSnapshotText, StringComparison.Ordinal))
                return;

            _lastSnapshotText = encoded;
            byte[] bytes = encoded.Length > 0 ? Encoding.UTF8.GetBytes(encoded) : new byte[0];
            PublishStateLocked(this, bytes, delegate
            {
                Ready = readyVal;
                if (seqChanged)
                    HandledRefreshSeq = requestedRefreshSeq;
            });
        }

        private byte[] BuildSnapshotBytes(bool updateCache)
        {
            string encoded;
            bool tapsIncreased;
            bool isReady = BuildSnapshotText(out encoded, out tapsIncreased);
            Ready = isReady ? 1 : 0;
            if (!isReady)
                return PassesUtf8 ?? new byte[0];
            if (updateCache)
                _lastSnapshotText = encoded;
            return encoded.Length > 0 ? Encoding.UTF8.GetBytes(encoded) : new byte[0];
        }

        private static bool BuildSnapshotText(out string encoded, out bool tapsIncreased)
        {
            encoded = string.Empty;
            tapsIncreased = false;

            PawPassManager mgr;
            CatInventory inv;
            if (!IsGameReady(out mgr, out inv))
                return false;

            List<PawPassEntity> playable = mgr.PlayablePasses;
            if (playable == null || playable.Count == 0)
                return true;

            StringBuilder sb = new StringBuilder(512);
            PawPassEntity activePass = mgr.ActivePass;

            for (int p = 0; p < playable.Count; ++p)
            {
                PawPassEntity pass = playable[p];
                if (!IsUnityAlive(pass))
                    continue;

                string code = pass.SeasonCode ?? string.Empty;
                string startDate = pass.StartDate ?? string.Empty;
                string endDate = pass.EndDate ?? string.Empty;
                bool hasStarted = pass.HasStarted;
                bool isPast = pass.IsPast;
                bool hasFree = pass.HasFreePass;
                bool hasPremium = pass.HasPremiumPass;
                bool isActive = object.ReferenceEquals(pass, activePass);
                bool canBeActive = PawPassManager.CanBeActive(pass);

                int totalMilestones = pass.TotalMilestones;
                int tpm = pass.RequiredTapsPerMilestone;
                int totalTaps = pass.TotalTaps;
                int taps = PawPassManager.TapsFor(pass);

                if (pass.IsJoined && !string.IsNullOrEmpty(code))
                {
                    int prevTaps;
                    if (LastSeenTaps.TryGetValue(code, out prevTaps) && taps > prevTaps)
                        tapsIncreased = true;
                    LastSeenTaps[code] = taps;
                }

                int eligibleTotal = 0;
                int eligibleClaimed = 0;
                int eligibleClaimable = 0;
                int eligibleLocked = 0;
                int freeUnclaimed = 0;
                int premiumUnclaimed = 0;
                int minLockedThreshold = 0;
                int maxLockedThreshold = 0;

                for (int i = 0; i < totalMilestones; ++i)
                {
                    int threshold = (i + 1) * tpm;
                    bool unlocked = tpm > 0 && taps >= threshold;

                    for (int track = 0; track < 2; ++track)
                    {
                        bool premium = track == 1;
                        if (premium ? !hasPremium : !hasFree)
                            continue;
                        List<PawPassMilestone> list = pass.Milestones(premium);
                        if (list == null || i >= list.Count)
                            continue;
                        PawPassMilestone milestone = list[i];
                        ++eligibleTotal;
                        bool unclaimed = milestone != null && milestone.ClaimToken != null && milestone.IsUnclaimed;
                        if (!unclaimed)
                        {
                            ++eligibleClaimed;
                            continue;
                        }
                        if (premium)
                            ++premiumUnclaimed;
                        else
                            ++freeUnclaimed;

                        if (unlocked)
                        {
                            bool canEx = milestone.ClaimExchange != null && milestone.ClaimExchange.CanExchange();
                            if (canEx)
                                ++eligibleClaimable;
                        }
                        else
                        {
                            ++eligibleLocked;
                            if (minLockedThreshold == 0 || threshold < minLockedThreshold)
                                minLockedThreshold = threshold;
                            if (threshold > maxLockedThreshold)
                                maxLockedThreshold = threshold;
                        }
                    }
                }

                int tapsNeededNext = minLockedThreshold > taps ? (minLockedThreshold - taps) : 0;
                int tapsNeededAll = maxLockedThreshold > taps ? (maxLockedThreshold - taps) : 0;

                if (sb.Length > 0)
                    sb.Append('\n');
                AppendEscaped(sb, code); sb.Append('\t');
                AppendEscaped(sb, startDate); sb.Append('\t');
                AppendEscaped(sb, endDate); sb.Append('\t');
                sb.Append(hasStarted ? '1' : '0').Append('\t');
                sb.Append(isPast ? '1' : '0').Append('\t');
                sb.Append(hasFree ? '1' : '0').Append('\t');
                sb.Append(hasPremium ? '1' : '0').Append('\t');
                sb.Append(isActive ? '1' : '0').Append('\t');
                sb.Append(canBeActive ? '1' : '0').Append('\t');
                sb.Append(taps).Append('\t');
                sb.Append(totalTaps).Append('\t');
                sb.Append(tpm).Append('\t');
                sb.Append(totalMilestones).Append('\t');
                sb.Append(eligibleTotal).Append('\t');
                sb.Append(eligibleClaimed).Append('\t');
                sb.Append(eligibleClaimable).Append('\t');
                sb.Append(eligibleLocked).Append('\t');
                sb.Append(tapsNeededNext).Append('\t');
                sb.Append(tapsNeededAll).Append('\t');
                sb.Append(freeUnclaimed).Append('\t');
                sb.Append(premiumUnclaimed);
            }

            encoded = sb.ToString();
            return true;
        }

        private void BumpSerial()
        {
            int baseSerial = Serial;
            if ((baseSerial & 1) != 0)
                ++baseSerial;
            Serial = baseSerial + 2;
        }

        private static void UpdateStatusLocked(PawPassAutoV1 instance, Action update)
        {
            int baseSerial = instance.Serial;
            if ((baseSerial & 1) != 0)
                ++baseSerial;
            instance.Serial = baseSerial + 1;
            if (update != null)
                update();
            instance.Serial = baseSerial + 2;
        }

        private static void PublishStateLocked(PawPassAutoV1 instance, byte[] bytes, Action extraUpdate = null)
        {
            byte[] payload = bytes ?? new byte[0];
            GCHandle nextPin = GCHandle.Alloc(payload, GCHandleType.Pinned);
            int slot = _snapshotPinCursor;
            _snapshotPinCursor = (_snapshotPinCursor + 1) % SnapshotPins.Length;
            GCHandle oldPin = SnapshotPins[slot];
            SnapshotPins[slot] = nextPin;

            int baseSerial = instance.Serial;
            if ((baseSerial & 1) != 0)
                ++baseSerial;
            instance.Serial = baseSerial + 1;
            PassesUtf8 = payload;
            if (extraUpdate != null)
                extraUpdate();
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
