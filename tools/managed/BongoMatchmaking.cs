using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Steamworks;

[assembly: System.Runtime.CompilerServices.RuntimeCompatibility]

namespace BongoHelper
{
    [StructLayout(LayoutKind.Sequential)]
    public sealed class RandomMatchmakingV1
    {
        public static RandomMatchmakingV1 Instance;
        private static GCHandle _instancePin;
        private static GCHandle _resultsPin;
        private static readonly object Sync = new object();

        public volatile int State;
        public static ulong[] Results = new ulong[0];
        public static string Error = string.Empty;
        public ulong Target;

        private long _generation;
        private static SearchRequest _request;

        private sealed class SearchRequest
        {
            internal CallResult<LobbyMatchList_t> Call;
            internal bool Registering = true;
            internal bool Canceled;
        }

        public static void Initialize()
        {
            lock (Sync)
            {
                if (Instance != null)
                    return;
                RandomMatchmakingV1 instance = new RandomMatchmakingV1();
                _instancePin = GCHandle.Alloc(instance, GCHandleType.Pinned);
                PublishResults(Results);
                Instance = instance;
            }
        }

        private static void PublishResults(ulong[] results)
        {
            GCHandle next = GCHandle.Alloc(results, GCHandleType.Pinned);
            GCHandle previous = _resultsPin;
            _resultsPin = next;
            Results = results;
            if (previous.IsAllocated)
                previous.Free();
        }

        private static bool IsLobby(ulong id)
        {
            CSteamID lobby = new CSteamID(id);
            return (id & 0xfffffffful) != 0 && lobby.IsValid()
                && lobby.GetEAccountType() == EAccountType.k_EAccountTypeChat
                && lobby.GetEUniverse() == EUniverse.k_EUniversePublic;
        }

        public void Begin()
        {
            SearchRequest previous;
            SearchRequest request = new SearchRequest();
            long generation;
            lock (Sync)
            {
                if (State == 1)
                    throw new InvalidOperationException("A lobby search is already pending.");
                previous = Detach();
                generation = _generation;
                State = 1;
                request.Call = CallResult<LobbyMatchList_t>.Create(
                    delegate(LobbyMatchList_t result, bool failed)
                    {
                        Complete(generation, result, failed);
                    });
                _request = request;
            }
            // Steamworks invokes callbacks while holding its registration lock.
            // Set/Dispose must run outside Sync to avoid reversing lock order.
            DisposeDetached(previous);
            try
            {
                lock (Sync)
                {
                    if (request.Canceled)
                        return;
                }
                SteamMatchmaking.AddRequestLobbyListDistanceFilter(
                    ELobbyDistanceFilter.k_ELobbyDistanceFilterWorldwide);
                SteamMatchmaking.AddRequestLobbyListFilterSlotsAvailable(1);
                SteamMatchmaking.AddRequestLobbyListResultCountFilter(250);
                SteamAPICall_t call = SteamMatchmaking.RequestLobbyList();
                if ((ulong)call == 0)
                    throw new InvalidOperationException("Steam did not accept the lobby search.");
                request.Call.Set(call);
            }
            catch (Exception error)
            {
                lock (Sync)
                {
                    if (generation == _generation)
                    {
                        Fail(error);
                        _request = null;
                    }
                    request.Canceled = true;
                }
                throw;
            }
            finally
            {
                bool dispose;
                lock (Sync)
                {
                    request.Registering = false;
                    dispose = request.Canceled;
                }
                if (dispose)
                    request.Call.Dispose();
            }
        }

        private void Complete(long generation, LobbyMatchList_t result, bool failed)
        {
            lock (Sync)
            {
                if (generation != _generation || State != 1)
                    return;
                try
                {
                    if (failed)
                        throw new InvalidOperationException("Steam lobby search failed.");
                    List<ulong> found = new List<ulong>();
                    HashSet<ulong> seen = new HashSet<ulong>();
                    uint count = Math.Min(result.m_nLobbiesMatching, 250u);
                    for (int i = 0; i < count; ++i)
                    {
                        CSteamID lobby = SteamMatchmaking.GetLobbyByIndex(i);
                        ulong id = (ulong)lobby;
                        if (!IsLobby(id) || !seen.Add(id))
                            continue;
                        int members = SteamMatchmaking.GetNumLobbyMembers(lobby);
                        int limit = SteamMatchmaking.GetLobbyMemberLimit(lobby);
                        if (members <= 0 || limit <= members)
                            continue;
                        if (!string.IsNullOrEmpty(SteamMatchmaking.GetLobbyData(lobby, "LobbyClosed")))
                            continue;
                        found.Add(id);
                    }
                    PublishResults(found.ToArray());
                    Error = string.Empty;
                    State = 2;
                }
                catch (Exception error)
                {
                    Fail(error);
                }
            }
        }

        private void Fail(Exception error)
        {
            PublishResults(new ulong[0]);
            Error = error.GetType().Name + ": " + error.Message;
            State = 3;
        }

        private SearchRequest Detach()
        {
            ++_generation;
            State = 0;
            SearchRequest request = _request;
            _request = null;
            if (request != null)
                request.Canceled = true;
            PublishResults(new ulong[0]);
            Error = string.Empty;
            Target = 0;
            return request != null && !request.Registering ? request : null;
        }

        private static void DisposeDetached(SearchRequest request)
        {
            if (request != null)
                request.Call.Dispose();
        }

        public void Cancel()
        {
            SearchRequest request;
            lock (Sync)
                request = Detach();
            DisposeDetached(request);
        }

        public void Join()
        {
            lock (Sync)
            {
                ulong target = Target;
                if (!IsLobby(target))
                    throw new ArgumentOutOfRangeException("Target", "Target is not a public-universe Steam lobby ID.");
                if (State == 1)
                    throw new InvalidOperationException("Cannot join while a lobby search is pending.");
                SteamAPICall_t call = SteamMatchmaking.JoinLobby(new CSteamID(target));
                if ((ulong)call == 0)
                    throw new InvalidOperationException("Steam did not accept the lobby join.");
            }
        }
    }
}

#if BONGO_STRIPPED_CORELIB
// StructLayout is encoded as type metadata by csc. Unity's trimmed mscorlib
// omits this compile-time attribute type, so supply its definition locally.
namespace System.Runtime.InteropServices
{
    [AttributeUsage(AttributeTargets.Class)]
    internal sealed class StructLayoutAttribute : Attribute
    {
        public StructLayoutAttribute(LayoutKind layoutKind) { }
    }
}
#endif
