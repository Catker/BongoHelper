"""Pure mock tests: never create a named pipe or attach to the game."""
import types
import unittest
from unittest.mock import Mock, call, patch

import bongo_pipe as P


def error(code):
    return P.pywintypes.error(code, "mock", "mock failure")


class TapPipeTests(unittest.TestCase):
    def setUp(self):
        self.patches = []

        def mock_attr(target, **kwargs):
            p = patch(target, **kwargs)
            self.patches.append(p)
            return p.start()

        self.create = mock_attr("bongo_pipe.win32pipe.CreateNamedPipe", return_value=101)
        self.connect = mock_attr("bongo_pipe.win32pipe.ConnectNamedPipe", return_value=0)
        self.event = mock_attr("bongo_pipe.win32event.CreateEvent", return_value=202)
        self.wait = mock_attr("bongo_pipe.win32event.WaitForSingleObject",
                              return_value=P.win32event.WAIT_OBJECT_0)
        self.reset = mock_attr("bongo_pipe.win32event.ResetEvent")
        self.overlapped = mock_attr("bongo_pipe.pywintypes.OVERLAPPED",
                                    side_effect=lambda: types.SimpleNamespace(hEvent=0))
        self.write = mock_attr("bongo_pipe.win32file.WriteFile", return_value=(0, 4))
        self.result = mock_attr("bongo_pipe.win32file.GetOverlappedResult", return_value=4)
        self.close_handle = mock_attr("bongo_pipe.win32file.CloseHandle")
        self.cancel = mock_attr("bongo_pipe._cancel_io")
        self.security = mock_attr("bongo_pipe._pipe_security", return_value=object())
        self.pipe = P.TapPipe()
        self.addCleanup(self.stop_patches)

    def stop_patches(self):
        for p in reversed(self.patches):
            p.stop()

    def test_pending_connect_polls_without_wait_or_new_handle(self):
        self.connect.return_value = P.ERROR_IO_PENDING
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.assertFalse(self.pipe.connect())
        self.assertFalse(self.pipe.connect())
        self.assertIsNone(self.pipe.handle)
        self.assertFalse(self.pipe.send())
        self.create.assert_called_once()
        self.connect.assert_called_once()
        self.result.assert_not_called()
        self.assertTrue(all(c.args[1] == 0 for c in self.wait.call_args_list))
        self.assertTrue(self.create.call_args.args[1] & P.win32file.FILE_FLAG_OVERLAPPED)
        self.wait.return_value = P.win32event.WAIT_OBJECT_0
        self.assertTrue(self.pipe.connect())
        self.assertEqual(self.pipe.handle, 101)
        self.result.assert_called_once_with(101, self.pipe._ov, False)

    def test_pending_connect_exception_is_expected(self):
        self.connect.side_effect = error(P.ERROR_IO_PENDING)
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.assertFalse(self.pipe.connect())
        self.assertTrue(self.pipe._connecting)

    def test_pipe_uses_user_security_and_retains_it_until_reconnect(self):
        self.assertTrue(self.pipe.connect())
        self.assertIs(self.create.call_args.args[-1], self.security.return_value)
        self.assertTrue(self.pipe.connect())
        self.security.assert_called_once_with()
        self.pipe.close()
        self.assertTrue(self.pipe.connect())
        self.assertEqual(self.security.call_count, 2)

    def test_security_failure_does_not_create_pipe_with_default_permissions(self):
        self.security.side_effect = error(5)
        with self.assertLogs("bongo_pipe", level="WARNING"):
            self.assertFalse(self.pipe.connect())
        self.create.assert_not_called()
        self.assertIsNone(self.pipe._pipe)
        self.security.side_effect = None
        self.assertTrue(self.pipe.connect())

    def test_client_connected_before_connect_call(self):
        for outcome in (P.ERROR_PIPE_CONNECTED, error(P.ERROR_PIPE_CONNECTED)):
            with self.subTest(outcome=outcome):
                self.connect.side_effect = outcome if isinstance(outcome, Exception) else None
                self.connect.return_value = outcome
                self.assertTrue(self.pipe.connect())
                self.assertEqual(self.pipe.handle, 101)
                self.pipe.close()
        self.cancel.assert_not_called()

    def test_frame_encoding_and_immediate_completion(self):
        self.assertTrue(self.pipe.connect())
        self.result.return_value = 6
        self.assertTrue(self.pipe.send(12))
        self.write.assert_called_once_with(101, b"\x00\x041\x002\x00", self.pipe._ov)
        self.assertEqual(self.pipe.frames, 1)
        self.assertIsNone(self.pipe._buffer)
        self.reset.assert_called_once_with(202)

    def test_one_pending_write_retains_buffer_and_counts_only_completion(self):
        self.pipe.connect()
        self.write.return_value = (P.ERROR_IO_PENDING, 0)
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.assertTrue(self.pipe.send(1))
        buffer = self.pipe._buffer
        ov = self.pipe._ov
        self.assertEqual(self.pipe.frames, 0)
        self.assertFalse(self.pipe.send(2))
        self.assertIs(self.pipe._buffer, buffer)
        self.assertIs(self.pipe._ov, ov)
        self.write.assert_called_once()
        self.wait.return_value = P.win32event.WAIT_OBJECT_0
        self.pipe.connect()  # poll completion without queuing another frame
        self.assertEqual(self.pipe.frames, 1)
        self.assertIsNone(self.pipe._buffer)
        self.pipe.connect()
        self.assertEqual(self.pipe.frames, 1)

    def test_pending_write_exception_retains_buffer(self):
        self.pipe.connect()
        self.write.side_effect = error(P.ERROR_IO_PENDING)
        self.assertTrue(self.pipe.send())
        self.assertIsNotNone(self.pipe._buffer)
        self.assertEqual(self.pipe.frames, 0)

    def test_incomplete_result_keeps_write_pending(self):
        self.pipe.connect()
        self.write.return_value = (P.ERROR_IO_PENDING, 0)
        self.result.side_effect = error(P.ERROR_IO_INCOMPLETE)
        self.assertTrue(self.pipe.send())
        self.assertFalse(self.pipe.send())
        self.assertEqual(self.pipe.frames, 0)
        self.write.assert_called_once()

    def test_broken_write_is_reported_and_next_connect_recreates_pipe(self):
        self.pipe.connect()
        self.write.side_effect = error(109)  # ERROR_BROKEN_PIPE
        with self.assertLogs("bongo_pipe", level="WARNING"):
            self.assertFalse(self.pipe.send())
        self.assertIsNone(self.pipe.handle)
        self.close_handle.assert_has_calls([call(101), call(202)])
        self.assertTrue(self.pipe.connect())
        self.assertEqual(self.create.call_count, 2)

    def test_partial_frame_is_not_counted(self):
        self.pipe.connect()
        self.result.return_value = 2
        with self.assertLogs("bongo_pipe", level="WARNING"):
            self.assertFalse(self.pipe.send())
        self.assertEqual(self.pipe.frames, 0)
        self.assertIsNone(self.pipe.handle)

    def test_close_cancels_connect_then_releases_handles_and_is_idempotent(self):
        self.connect.return_value = P.ERROR_IO_PENDING
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.pipe.connect()
        order = Mock()
        order.attach_mock(self.cancel, "cancel")
        order.attach_mock(self.result, "result")
        order.attach_mock(self.close_handle, "close")
        self.result.side_effect = error(P.ERROR_OPERATION_ABORTED)
        ov = self.pipe._ov
        self.pipe.close()
        self.assertEqual(order.mock_calls,
                         [call.cancel(101), call.result(101, ov, True),
                          call.close(101), call.close(202)])
        self.pipe.close()
        self.cancel.assert_called_once()
        self.assertIsNone(self.pipe._ov)

    def test_close_retains_write_buffer_until_cancellation_completes(self):
        self.pipe.connect()
        self.write.return_value = (P.ERROR_IO_PENDING, 0)
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.pipe.send()
        buffer = self.pipe._buffer
        ov = self.pipe._ov

        def cancelled(handle, operation, wait):
            self.assertIs(self.pipe._buffer, buffer)
            self.assertIs(operation, ov)
            self.assertTrue(wait)
            self.close_handle.assert_not_called()
            raise error(P.ERROR_OPERATION_ABORTED)

        self.result.side_effect = cancelled
        self.pipe.close()
        self.assertEqual(self.pipe.frames, 0)
        self.assertIsNone(self.pipe._buffer)
        self.assertEqual(self.close_handle.call_count, 2)

    def test_completion_winning_cancel_race_counts_once(self):
        self.pipe.connect()
        self.write.return_value = (P.ERROR_IO_PENDING, 0)
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.pipe.send()
        self.pipe.close()
        self.pipe.close()
        self.assertEqual(self.pipe.frames, 1)

    def test_cancel_failure_retains_active_operation_and_reports_error(self):
        self.pipe.connect()
        self.write.return_value = (P.ERROR_IO_PENDING, 0)
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.pipe.send()
        self.cancel.side_effect = OSError("cancel failed")
        with self.assertRaisesRegex(OSError, "cancel failed"):
            self.pipe.close()
        self.assertIsNotNone(self.pipe._buffer)
        self.close_handle.assert_not_called()

    def test_failed_create_and_event_allocation_release_only_created_handles(self):
        self.create.side_effect = error(5)
        with self.assertLogs("bongo_pipe", level="WARNING"):
            self.assertFalse(self.pipe.connect())
        self.close_handle.assert_not_called()
        self.create.side_effect = None
        self.event.side_effect = error(8)
        with self.assertLogs("bongo_pipe", level="WARNING"):
            self.assertFalse(self.pipe.connect())
        self.close_handle.assert_called_once_with(101)

    def test_ready_reads_state_without_native_calls(self):
        self.assertFalse(self.pipe.ready)
        self.pipe.connect()
        for _ in range(5):
            self.assertTrue(self.pipe.ready)
        self.wait.assert_not_called()
        self.result.assert_not_called()
        self.write.return_value = (P.ERROR_IO_PENDING, 0)
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.pipe.send()
        count = self.wait.call_count
        for _ in range(5):
            self.assertFalse(self.pipe.ready)
        self.assertEqual(self.wait.call_count, count)
        self.assertEqual(self.pipe.handle, 101)
        self.assertFalse(self.pipe.send())
        self.assertEqual(self.pipe.handle, 101)
        self.wait.return_value = P.win32event.WAIT_OBJECT_0
        self.pipe.connect()
        self.assertTrue(self.pipe.ready)

    def test_close_failure_retains_only_failed_handle_for_retry(self):
        for failed in (101, 202):
            with self.subTest(failed=failed):
                self.pipe = P.TapPipe()
                self.pipe.connect()
                ov = self.pipe._ov
                self.close_handle.reset_mock()
                self.close_handle.side_effect = lambda handle: (
                    (_ for _ in ()).throw(OSError("close denied")) if handle == failed else None)
                with self.assertLogs("bongo_pipe", level="WARNING"), \
                        self.assertRaisesRegex(OSError, "close denied"):
                    self.pipe.close()
                self.assertIsNone(self.pipe.handle)
                self.assertFalse(self.pipe.ready)
                self.assertEqual(self.pipe._pipe, 101 if failed == 101 else None)
                self.assertIs(self.pipe._ov, ov if failed == 202 else None)
                self.close_handle.assert_has_calls([call(101), call(202)])
                self.close_handle.reset_mock()
                self.close_handle.side_effect = None
                self.pipe.close()
                self.close_handle.assert_called_once_with(failed)
                self.assertIsNone(self.pipe._pipe)
                self.assertIsNone(self.pipe._ov)
                self.assertTrue(self.pipe.connect())
                self.pipe.close()

    def test_unknown_cancel_completion_preserves_in_use_operation(self):
        self.pipe.connect()
        self.write.return_value = (P.ERROR_IO_PENDING, 0)
        self.wait.return_value = P.win32event.WAIT_TIMEOUT
        self.pipe.send()
        ov, buffer = self.pipe._ov, self.pipe._buffer
        self.result.side_effect = error(P.ERROR_IO_INCOMPLETE)
        with self.assertLogs("bongo_pipe", level="WARNING"), self.assertRaises(P.pywintypes.error):
            self.pipe.close()
        self.assertIs(self.pipe._ov, ov)
        self.assertIs(self.pipe._buffer, buffer)
        self.assertEqual(self.pipe._pipe, 101)
        self.close_handle.assert_not_called()
        self.result.side_effect = error(P.ERROR_OPERATION_ABORTED)
        self.pipe.close()
        self.assertIsNone(self.pipe._ov)

    def test_int32_boundaries_are_encoded(self):
        for taps in (0, 0x7fffffff):
            with self.subTest(taps=taps):
                self.pipe.connect()
                payload = str(taps).encode("utf-16-le")
                self.result.return_value = len(payload) + 2
                self.assertTrue(self.pipe.send(taps))
                self.assertEqual(self.write.call_args.args[1],
                                 len(payload).to_bytes(2, "big") + payload)
                self.pipe.close()

    def test_invalid_tap_count_is_rejected(self):
        for taps in (-1, 1.5, "1", True, False, 0x80000000, 10**100):
            with self.subTest(taps=taps), self.assertRaises(ValueError):
                self.pipe.send(taps)
        self.write.assert_not_called()


class PipeSecurityTests(unittest.TestCase):
    def setUp(self):
        self.token = Mock()
        self.user = object()
        self.dacl = Mock()
        self.attributes = Mock()
        self.patches = [
            patch.object(P.win32api, "GetCurrentProcess", return_value=303),
            patch.object(P.win32security, "OpenProcessToken", return_value=self.token),
            patch.object(P.win32security, "GetTokenInformation",
                         side_effect=lambda token, kind: (
                             (self.user, 0) if kind == P.win32security.TokenUser
                             else self.dacl)),
            patch.object(P.pywintypes, "SECURITY_ATTRIBUTES", return_value=self.attributes),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_adds_user_read_write_and_preserves_existing_dacl(self):
        self.assertIs(P._pipe_security(), self.attributes)
        P.win32security.OpenProcessToken.assert_called_once_with(303, P.win32con.TOKEN_QUERY)
        self.dacl.AddAccessAllowedAce.assert_called_once_with(
            P.win32security.ACL_REVISION,
            P.win32con.GENERIC_READ | P.win32con.GENERIC_WRITE, self.user)
        self.attributes.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl.assert_called_once_with(
            True, self.dacl, False)
        self.token.Close.assert_called_once_with()

    def test_missing_default_dacl_creates_user_acl_instead_of_null_dacl(self):
        dacl = Mock()
        self.dacl = None
        with patch.object(P.win32security, "ACL", return_value=dacl):
            P._pipe_security()
        dacl.AddAccessAllowedAce.assert_called_once_with(
            P.win32security.ACL_REVISION,
            P.win32con.GENERIC_READ | P.win32con.GENERIC_WRITE, self.user)
        self.attributes.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl.assert_called_once_with(
            True, dacl, False)

    def test_failed_token_lookup_closes_token_and_propagates(self):
        P.win32security.GetTokenInformation.side_effect = error(5)
        with self.assertRaises(P.pywintypes.error):
            P._pipe_security()
        self.token.Close.assert_called_once_with()
        P.pywintypes.SECURITY_ATTRIBUTES.assert_not_called()


class CancelIoTests(unittest.TestCase):
    def test_system_cancel_signature_and_completion_race(self):
        for success, last_error in ((True, 0), (False, P.ERROR_NOT_FOUND)):
            with self.subTest(success=success, error=last_error):
                cancel = Mock(return_value=success)
                dll = Mock(CancelIoEx=cancel)
                with patch.object(P.ctypes, "WinDLL", return_value=dll) as load, \
                        patch.object(P.ctypes, "get_last_error", return_value=last_error):
                    P._cancel_io(101)
                load.assert_called_once_with("kernel32", use_last_error=True)
                cancel.assert_called_once_with(101, None)
                self.assertEqual(cancel.argtypes, [P.wintypes.HANDLE, P.wintypes.LPVOID])
                self.assertIs(cancel.restype, P.wintypes.BOOL)

    def test_cancel_error_is_propagated(self):
        dll = Mock(CancelIoEx=Mock(return_value=False))
        with patch.object(P.ctypes, "WinDLL", return_value=dll), \
                patch.object(P.ctypes, "get_last_error", return_value=5), \
                patch.object(P.ctypes, "WinError", return_value=OSError("access denied")), \
                self.assertRaisesRegex(OSError, "access denied"):
            P._cancel_io(101)


if __name__ == "__main__":
    unittest.main()
