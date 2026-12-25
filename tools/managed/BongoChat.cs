using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using Heathen.SteamworksIntegration;
using SteamTools;
using Steamworks;

[assembly: System.Runtime.CompilerServices.RuntimeCompatibility]

namespace BongoHelper
{
    [StructLayout(LayoutKind.Sequential)]
    public sealed class RoomChatV2
    {
        public const int Capacity = 256;
        public const int MaxMessageChars = 512;
        public const int MaxNameChars = 128;
        public const int MaxCachedMemberNames = 512;
        public const int KindChat = 1;
        public const int KindEnter = 2;
        public const int KindLeave = 3;
        public const int KindMemberJoin = 4;
        public const int KindMemberLeave = 5;
        public const int KindRoomName = 6;
        public const int KindMemberName = 7;

        public static RoomChatV2 Instance;
        private static GCHandle _instancePin;
        private static readonly GCHandle[] FeedPins = new GCHandle[4];
        private static int _feedPinCursor;
        private static readonly object Sync = new object();

        public volatile int Active;
        public volatile int Serial;
        public volatile int HeadSeq;
        public volatile int DroppedCount;
        public ulong CurrentLobbyId;
        public static byte[] FeedUtf8 = new byte[0];

        private static readonly List<Entry> Entries = new List<Entry>(Capacity);
        private static readonly Dictionary<ulong, string> MemberNames = new Dictionary<ulong, string>();
        private static readonly HashSet<ulong> PendingNameUsers = new HashSet<ulong>();
        private static int _nextSeq;
        private static string _currentLobbyName = string.Empty;
        private static bool _subscribed;
        private static readonly DateTime UnixEpoch =
            new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc);

        [Serializable]
        private sealed class LobbyMessage
        {
            public int Channel = 0;
            public string Message = null;
        }

        private sealed class Entry
        {
            public int Seq;
            public int Kind;
            public long TimestampMs;
            public ulong LobbyId;
            public ulong SenderId;
            public bool IsMe;
            public string RoomName;
            public string SenderName;
            public string Message;
        }

        public static void Initialize()
        {
            ulong attachedLobby = SafeCurrentLobbyId();
            string attachedName = attachedLobby != 0ul ? SafeLobbyName(attachedLobby) : string.Empty;
            if (attachedLobby != 0ul && string.IsNullOrEmpty(attachedName))
                SafeRequestLobbyData(attachedLobby);
            Dictionary<ulong, string> seeded = attachedLobby != 0ul
                ? SafeReadMemberNames(attachedLobby)
                : null;

            lock (Sync)
            {
                if (Instance == null)
                {
                    RoomChatV2 instance = new RoomChatV2();
                    _instancePin = GCHandle.Alloc(instance, GCHandleType.Pinned);
                    PublishFeedLocked(instance, new byte[0]);
                    Instance = instance;
                }
                if (!_subscribed)
                {
                    Events.OnLobbyChatMsg += OnLobbyChatMsg;
                    Events.OnLobbyEnterSuccess += OnLobbyEntered;
                    Events.OnLobbyLeave += OnLobbyLeft;
                    Events.OnLobbyDataUpdate += OnLobbyDataUpdate;
                    Events.OnLobbyChatUpdate += OnLobbyChatUpdate;
                    Events.OnPersonaStateChange += OnPersonaStateChange;
                    _subscribed = true;
                }
                Instance.Active = 1;
                if (attachedLobby != 0ul && attachedLobby != Instance.CurrentLobbyId)
                {
                    Instance.CurrentLobbyId = attachedLobby;
                    _currentLobbyName = attachedName;
                    ResetMemberCacheLocked(seeded);
                    AppendLocked(KindEnter, DateTime.UtcNow, attachedLobby, 0ul, false,
                        attachedName, string.Empty, "attached");
                }
                else if (attachedLobby == 0ul)
                {
                    Instance.CurrentLobbyId = 0ul;
                    _currentLobbyName = string.Empty;
                    ResetMemberCacheLocked(null);
                }
            }
        }

        public void Shutdown()
        {
            lock (Sync)
            {
                if (_subscribed)
                {
                    Events.OnLobbyChatMsg -= OnLobbyChatMsg;
                    Events.OnLobbyEnterSuccess -= OnLobbyEntered;
                    Events.OnLobbyLeave -= OnLobbyLeft;
                    Events.OnLobbyDataUpdate -= OnLobbyDataUpdate;
                    Events.OnLobbyChatUpdate -= OnLobbyChatUpdate;
                    Events.OnPersonaStateChange -= OnPersonaStateChange;
                    _subscribed = false;
                }
                if (Instance != null)
                {
                    Instance.Active = 0;
                    Instance.CurrentLobbyId = 0ul;
                    _currentLobbyName = string.Empty;
                    Entries.Clear();
                    ResetMemberCacheLocked(null);
                    PublishFeedLocked(Instance, new byte[0]);
                }
            }
        }

        private static void OnLobbyEntered(LobbyData lobby)
        {
            RoomChatV2 instance = Instance;
            if (instance == null || instance.Active == 0)
                return;
            ulong lobbyId = lobby.IsValid ? lobby.SteamId.m_SteamID : 0ul;
            if (lobbyId == 0ul)
                return;
            string roomName = SafeLobbyName(lobbyId);
            if (string.IsNullOrEmpty(roomName))
                SafeRequestLobbyData(lobbyId);
            Dictionary<ulong, string> seeded = SafeReadMemberNames(lobbyId);
            DateTime now = DateTime.UtcNow;

            lock (Sync)
            {
                if (!_subscribed || Instance == null || Instance.Active == 0)
                    return;
                Instance.CurrentLobbyId = lobbyId;
                _currentLobbyName = roomName;
                ResetMemberCacheLocked(seeded);
                AppendLocked(KindEnter, now, lobbyId, 0ul, false,
                    roomName, string.Empty, string.Empty);
            }
        }

        private static void OnLobbyDataUpdate(LobbyData lobby, LobbyMemberData? member)
        {
            RoomChatV2 instance = Instance;
            if (instance == null || instance.Active == 0)
                return;
            ulong lobbyId = lobby.IsValid ? lobby.SteamId.m_SteamID : 0ul;
            if (lobbyId == 0ul || instance.CurrentLobbyId != lobbyId)
                return;
            string roomName = SafeLobbyName(lobbyId);
            if (string.IsNullOrEmpty(roomName))
                return;
            DateTime now = DateTime.UtcNow;

            lock (Sync)
            {
                if (!_subscribed || Instance == null || Instance.Active == 0
                    || Instance.CurrentLobbyId != lobbyId)
                    return;
                if (string.Equals(roomName, _currentLobbyName, StringComparison.Ordinal))
                    return;
                bool wasEmpty = string.IsNullOrEmpty(_currentLobbyName);
                _currentLobbyName = roomName;
                bool patched = false;
                for (int i = Entries.Count - 1; i >= 0; --i)
                {
                    Entry item = Entries[i];
                    if (item.LobbyId != lobbyId)
                        break;
                    if (string.IsNullOrEmpty(item.RoomName))
                    {
                        item.RoomName = roomName;
                        patched = true;
                    }
                }
                if (wasEmpty)
                {
                    AppendLocked(KindRoomName, now, lobbyId, 0ul, false,
                        roomName, string.Empty, string.Empty);
                }
                else if (patched)
                {
                    PublishFeedLocked(Instance, EncodeEntriesLocked());
                }
            }
        }

        private static void OnLobbyLeft(LobbyData lobby)
        {
            RoomChatV2 instance = Instance;
            if (instance == null || instance.Active == 0)
                return;
            ulong lobbyId = lobby.IsValid ? lobby.SteamId.m_SteamID : 0ul;
            string roomName = lobbyId != 0ul ? SafeLobbyName(lobbyId) : string.Empty;
            DateTime now = DateTime.UtcNow;

            lock (Sync)
            {
                if (!_subscribed || Instance == null || Instance.Active == 0)
                    return;
                if (lobbyId == 0ul)
                    lobbyId = Instance.CurrentLobbyId;
                if (string.IsNullOrEmpty(roomName))
                    roomName = _currentLobbyName;
                Instance.CurrentLobbyId = 0ul;
                _currentLobbyName = string.Empty;
                ResetMemberCacheLocked(null);
                if (lobbyId != 0ul)
                {
                    AppendLocked(KindLeave, now, lobbyId, 0ul, false,
                        roomName, string.Empty, string.Empty);
                }
            }
        }

        private static void OnLobbyChatUpdate(LobbyData lobby, UserData user,
            EChatMemberStateChange changes)
        {
            RoomChatV2 instance = Instance;
            if (instance == null || instance.Active == 0)
                return;
            ulong lobbyId = lobby.IsValid ? lobby.SteamId.m_SteamID : 0ul;
            ulong userId = user.id.m_SteamID;
            if (lobbyId == 0ul || userId == 0ul)
                return;
            if (SafeIsMe(userId))
                return;

            int kind = 0;
            string reason = string.Empty;
            if ((changes & EChatMemberStateChange.k_EChatMemberStateChangeEntered) != 0)
            {
                kind = KindMemberJoin;
            }
            else if ((changes & EChatMemberStateChange.k_EChatMemberStateChangeBanned) != 0)
            {
                kind = KindMemberLeave;
                reason = "banned";
            }
            else if ((changes & EChatMemberStateChange.k_EChatMemberStateChangeKicked) != 0)
            {
                kind = KindMemberLeave;
                reason = "kicked";
            }
            else if ((changes & EChatMemberStateChange.k_EChatMemberStateChangeDisconnected) != 0)
            {
                kind = KindMemberLeave;
                reason = "disconnected";
            }
            else if ((changes & EChatMemberStateChange.k_EChatMemberStateChangeLeft) != 0)
            {
                kind = KindMemberLeave;
            }
            else
            {
                return;
            }

            string senderName = Truncate(SafeSenderName(userId, false), MaxNameChars);
            string roomName = SafeLobbyName(lobbyId);
            DateTime now = DateTime.UtcNow;
            bool needRequestInfo = false;

            lock (Sync)
            {
                if (!_subscribed || Instance == null || Instance.Active == 0)
                    return;
                if (Instance.CurrentLobbyId != 0ul && lobbyId != Instance.CurrentLobbyId)
                    return;
                if (Instance.CurrentLobbyId == 0ul)
                {
                    Instance.CurrentLobbyId = lobbyId;
                    _currentLobbyName = roomName;
                }
                else if (!string.IsNullOrEmpty(roomName))
                {
                    _currentLobbyName = roomName;
                }
                else
                {
                    roomName = _currentLobbyName;
                }

                if (string.IsNullOrEmpty(senderName))
                {
                    string cached;
                    if (MemberNames.TryGetValue(userId, out cached) && !string.IsNullOrEmpty(cached))
                    {
                        senderName = cached;
                    }
                    else
                    {
                        needRequestInfo = true;
                        if (PendingNameUsers.Count < MaxCachedMemberNames)
                            PendingNameUsers.Add(userId);
                    }
                }

                if (kind == KindMemberJoin)
                {
                    if (!string.IsNullOrEmpty(senderName))
                    {
                        CacheMemberNameLocked(userId, senderName);
                        PendingNameUsers.Remove(userId);
                    }
                }
                else
                {
                    MemberNames.Remove(userId);
                }

                AppendLocked(kind, now, lobbyId, userId, false,
                    roomName, senderName, reason);
            }

            if (needRequestInfo)
                SafeRequestUserInfo(userId);
        }

        private static void OnPersonaStateChange(UserData user, EPersonaChange changeFlag)
        {
            RoomChatV2 instance = Instance;
            if (instance == null || instance.Active == 0)
                return;
            ulong userId = user.id.m_SteamID;
            if (userId == 0ul)
                return;

            bool pending;
            lock (Sync)
            {
                pending = _subscribed && Instance != null && Instance.Active != 0
                    && PendingNameUsers.Contains(userId);
            }
            if (!pending)
                return;

            string resolved = Truncate(SafeSenderName(userId, false), MaxNameChars);
            if (string.IsNullOrEmpty(resolved))
                return;
            DateTime now = DateTime.UtcNow;

            lock (Sync)
            {
                if (!_subscribed || Instance == null || Instance.Active == 0
                    || !PendingNameUsers.Remove(userId))
                    return;
                CacheMemberNameLocked(userId, resolved);
                for (int i = Entries.Count - 1; i >= 0; --i)
                {
                    Entry item = Entries[i];
                    if (item.SenderId == userId && string.IsNullOrEmpty(item.SenderName))
                        item.SenderName = resolved;
                }
                AppendLocked(KindMemberName, now, Instance.CurrentLobbyId, userId, false,
                    _currentLobbyName, resolved, string.Empty);
            }
        }

        private static void OnLobbyChatMsg(LobbyChatMsg msg)
        {
            RoomChatV2 instance = Instance;
            if (instance == null || instance.Active == 0)
                return;
            if (msg.data == null || msg.data.Length == 0)
                return;

            LobbyMessage parsed;
            if (!msg.TryFromJson<LobbyMessage>(out parsed) || parsed == null)
                return;
            if (parsed.Channel != 3 || string.IsNullOrEmpty(parsed.Message))
                return;

            string text = Truncate(parsed.Message, MaxMessageChars);
            ulong lobbyId = msg.lobby.IsValid ? msg.lobby.SteamId.m_SteamID : SafeCurrentLobbyId();
            ulong senderId = msg.sender.id.m_SteamID;
            bool isMe = SafeIsMe(senderId);
            string senderName = Truncate(SafeSenderName(senderId, isMe), MaxNameChars);
            string roomName = lobbyId != 0ul ? SafeLobbyName(lobbyId) : string.Empty;
            DateTime utc = ResolveTimestampUtc(msg.ReceivedTime);
            bool needRequestInfo = false;

            lock (Sync)
            {
                if (!_subscribed || Instance == null || Instance.Active == 0)
                    return;
                if (lobbyId != 0ul && lobbyId != Instance.CurrentLobbyId)
                {
                    Instance.CurrentLobbyId = lobbyId;
                    _currentLobbyName = roomName;
                    ResetMemberCacheLocked(null);
                }
                else if (!string.IsNullOrEmpty(roomName))
                {
                    _currentLobbyName = roomName;
                }
                else
                {
                    roomName = _currentLobbyName;
                }

                if (!isMe && senderId != 0ul)
                {
                    if (!string.IsNullOrEmpty(senderName))
                    {
                        CacheMemberNameLocked(senderId, senderName);
                        PendingNameUsers.Remove(senderId);
                    }
                    else
                    {
                        string cached;
                        if (MemberNames.TryGetValue(senderId, out cached) && !string.IsNullOrEmpty(cached))
                        {
                            senderName = cached;
                        }
                        else
                        {
                            needRequestInfo = true;
                            if (PendingNameUsers.Count < MaxCachedMemberNames)
                                PendingNameUsers.Add(senderId);
                        }
                    }
                }

                AppendLocked(KindChat, utc, lobbyId, senderId, isMe,
                    roomName, senderName, text);
            }

            if (needRequestInfo)
                SafeRequestUserInfo(senderId);
        }

        private static void ResetMemberCacheLocked(Dictionary<ulong, string> seeded)
        {
            MemberNames.Clear();
            PendingNameUsers.Clear();
            if (seeded == null)
                return;
            foreach (KeyValuePair<ulong, string> kv in seeded)
            {
                if (MemberNames.Count >= MaxCachedMemberNames)
                    break;
                if (kv.Key != 0ul && !string.IsNullOrEmpty(kv.Value))
                    MemberNames[kv.Key] = kv.Value;
            }
        }

        private static void CacheMemberNameLocked(ulong userId, string name)
        {
            if (userId == 0ul || string.IsNullOrEmpty(name))
                return;
            if (MemberNames.ContainsKey(userId) || MemberNames.Count < MaxCachedMemberNames)
                MemberNames[userId] = name;
        }

        private static void AppendLocked(int kind, DateTime utc, ulong lobbyId,
            ulong senderId, bool isMe, string roomName, string senderName, string message)
        {
            if (Instance == null)
                return;
            ++_nextSeq;
            if (Entries.Count >= Capacity)
            {
                Entries.RemoveAt(0);
                Instance.DroppedCount = Instance.DroppedCount + 1;
            }
            Entries.Add(new Entry
            {
                Seq = _nextSeq,
                Kind = kind,
                TimestampMs = ToUnixMs(utc),
                LobbyId = lobbyId,
                SenderId = senderId,
                IsMe = isMe,
                RoomName = roomName ?? string.Empty,
                SenderName = senderName ?? string.Empty,
                Message = message ?? string.Empty,
            });
            byte[] encoded = EncodeEntriesLocked();
            PublishFeedLocked(Instance, encoded);
        }

        private static byte[] EncodeEntriesLocked()
        {
            if (Entries.Count == 0)
                return new byte[0];
            StringBuilder sb = new StringBuilder(Entries.Count * 96);
            for (int i = 0; i < Entries.Count; ++i)
            {
                Entry item = Entries[i];
                if (i > 0)
                    sb.Append('\n');
                sb.Append(item.Seq).Append('\t');
                sb.Append(item.Kind).Append('\t');
                sb.Append(item.TimestampMs).Append('\t');
                sb.Append(item.LobbyId).Append('\t');
                sb.Append(item.SenderId).Append('\t');
                sb.Append(item.IsMe ? '1' : '0').Append('\t');
                AppendEscaped(sb, item.RoomName);
                sb.Append('\t');
                AppendEscaped(sb, item.SenderName);
                sb.Append('\t');
                AppendEscaped(sb, item.Message);
            }
            return Encoding.UTF8.GetBytes(sb.ToString());
        }

        private static void PublishFeedLocked(RoomChatV2 instance, byte[] bytes)
        {
            byte[] payload = bytes ?? new byte[0];
            GCHandle nextPin = GCHandle.Alloc(payload, GCHandleType.Pinned);
            int slot = _feedPinCursor;
            _feedPinCursor = (_feedPinCursor + 1) % FeedPins.Length;
            GCHandle oldPin = FeedPins[slot];
            FeedPins[slot] = nextPin;

            // Seqlock protocol: odd Serial while updating, even Serial once stable.
            int baseSerial = instance.Serial;
            if ((baseSerial & 1) != 0)
                ++baseSerial;
            instance.Serial = baseSerial + 1;
            FeedUtf8 = payload;
            instance.HeadSeq = _nextSeq;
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

        private static long ToUnixMs(DateTime utc)
        {
            double ms = (utc - UnixEpoch).TotalMilliseconds;
            return ms > 0.0 ? (long)ms : 0L;
        }

        private static DateTime ResolveTimestampUtc(DateTime received)
        {
            if (received.Ticks <= 0L)
                return DateTime.UtcNow;
            if (received.Kind == DateTimeKind.Utc)
                return received;
            return received.ToUniversalTime();
        }

        private static ulong SafeCurrentLobbyId()
        {
            try
            {
                LobbyData current = LobbyData.Current;
                return current.IsValid ? current.SteamId.m_SteamID : 0ul;
            }
            catch
            {
                return 0ul;
            }
        }

        private static string SafeLobbyName(ulong lobbyId)
        {
            if (lobbyId == 0ul)
                return string.Empty;
            try
            {
                string name = SteamMatchmaking.GetLobbyData(new CSteamID(lobbyId), "LOBBY_NAME");
                return Truncate(CleanSingleLine(name), MaxNameChars);
            }
            catch
            {
                return string.Empty;
            }
        }

        private static void SafeRequestLobbyData(ulong lobbyId)
        {
            if (lobbyId == 0ul)
                return;
            try
            {
                SteamMatchmaking.RequestLobbyData(new CSteamID(lobbyId));
            }
            catch
            {
            }
        }

        private static void SafeRequestUserInfo(ulong userId)
        {
            if (userId == 0ul)
                return;
            try
            {
                SteamFriends.RequestUserInformation(new CSteamID(userId), true);
            }
            catch
            {
            }
        }

        private static Dictionary<ulong, string> SafeReadMemberNames(ulong lobbyId)
        {
            Dictionary<ulong, string> map = new Dictionary<ulong, string>();
            if (lobbyId == 0ul)
                return map;
            try
            {
                CSteamID lid = new CSteamID(lobbyId);
                ulong myId = 0ul;
                try
                {
                    myId = SteamUser.GetSteamID().m_SteamID;
                }
                catch
                {
                }
                int count = SteamMatchmaking.GetNumLobbyMembers(lid);
                if (count > MaxCachedMemberNames)
                    count = MaxCachedMemberNames;
                for (int i = 0; i < count; ++i)
                {
                    CSteamID mid = SteamMatchmaking.GetLobbyMemberByIndex(lid, i);
                    ulong uid = mid.m_SteamID;
                    if (uid == 0ul || uid == myId)
                        continue;
                    string name = Truncate(SafeSenderName(uid, false), MaxNameChars);
                    if (!string.IsNullOrEmpty(name))
                        map[uid] = name;
                }
            }
            catch
            {
            }
            return map;
        }

        private static bool SafeIsMe(ulong senderId)
        {
            if (senderId == 0ul)
                return false;
            try
            {
                return SteamUser.GetSteamID().m_SteamID == senderId;
            }
            catch
            {
                return false;
            }
        }

        private static string SafeSenderName(ulong senderId, bool isMe)
        {
            if (senderId == 0ul)
                return string.Empty;
            try
            {
                CSteamID sid = new CSteamID(senderId);
                if (!isMe)
                {
                    string nick = CleanSingleLine(SteamFriends.GetPlayerNickname(sid));
                    if (IsValidName(nick))
                        return nick;
                }
                string persona = CleanSingleLine(SteamFriends.GetFriendPersonaName(sid));
                if (IsValidName(persona))
                    return persona;
            }
            catch
            {
            }
            return string.Empty;
        }

        private static bool IsValidName(string name)
        {
            return !string.IsNullOrEmpty(name)
                && !string.Equals(name, "[unknown]", StringComparison.OrdinalIgnoreCase)
                && !string.Equals(name, "[unknown name]", StringComparison.OrdinalIgnoreCase);
        }

        private static string CleanSingleLine(string value)
        {
            if (string.IsNullOrEmpty(value))
                return string.Empty;
            string trimmed = value.Trim();
            if (trimmed.Length == 0)
                return string.Empty;
            StringBuilder sb = new StringBuilder(trimmed.Length);
            bool prevSpace = false;
            for (int i = 0; i < trimmed.Length; ++i)
            {
                char ch = trimmed[i];
                if (char.IsWhiteSpace(ch))
                {
                    if (!prevSpace)
                    {
                        sb.Append(' ');
                        prevSpace = true;
                    }
                }
                else if (ch != '\0')
                {
                    sb.Append(ch);
                    prevSpace = false;
                }
            }
            return sb.ToString();
        }

        private static string Truncate(string value, int maxChars)
        {
            if (string.IsNullOrEmpty(value) || value.Length <= maxChars)
                return value ?? string.Empty;
            return value.Substring(0, maxChars);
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
