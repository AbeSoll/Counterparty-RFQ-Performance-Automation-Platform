from __future__ import annotations

import unittest
from unittest.mock import patch

import department_server


class OriginFallbackTests(unittest.TestCase):
    def test_localhost_origin_is_unchanged(self):
        self.assertEqual(department_server.resolve_serving_origin('http://127.0.0.1:8081'), 'http://127.0.0.1:8081')

    def test_https_origin_is_unchanged(self):
        self.assertEqual(department_server.resolve_serving_origin('https://rfq.example.com'), 'https://rfq.example.com')

    def test_stale_lan_ip_falls_back_to_localhost(self):
        with patch.object(department_server, '_listen_address_available', return_value=False):
            self.assertEqual(department_server.resolve_serving_origin('http://10.187.198.253:8081'),
                             'http://127.0.0.1:8081')

    def test_reachable_lan_ip_is_kept(self):
        with patch.object(department_server, '_listen_address_available', return_value=True):
            self.assertEqual(department_server.resolve_serving_origin('http://10.1.2.3:8081'), 'http://10.1.2.3:8081')

    def test_windows_10049_error_is_treated_as_not_local(self):
        error = OSError(10049, 'The requested address is not valid in its context')
        with patch('department_server.socket.socket') as sock:
            sock.return_value.__enter__.return_value.bind.side_effect = error
            self.assertFalse(department_server._listen_address_available('10.1.2.3', 8081))

    def test_busy_port_is_not_mistaken_for_a_stale_ip(self):
        error = OSError(98, 'Address already in use')
        with patch('department_server.socket.socket') as sock:
            sock.return_value.__enter__.return_value.bind.side_effect = error
            self.assertTrue(department_server._listen_address_available('127.0.0.1', 8081))

    def test_address_not_available_error_is_detected(self):
        # 192.0.2.1 is TEST-NET-1, never assigned to a local adapter.
        self.assertFalse(department_server._listen_address_available('192.0.2.1', 8081))


if __name__ == '__main__':
    unittest.main()
