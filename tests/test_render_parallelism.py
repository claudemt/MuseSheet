import unittest
from unittest.mock import patch

from app.score2audio import render


class SafeWorkersTests(unittest.TestCase):
    def test_cpu_and_memory_caps_prevent_oversubscription(self):
        with patch.object(render, 'available_gb', return_value=100.0), \
             patch.object(render.os, 'cpu_count', return_value=20):
            self.assertEqual(render.safe_workers(8), 2)
        with patch.object(render, 'available_gb', return_value=100.0), \
             patch.object(render.os, 'cpu_count', return_value=64):
            self.assertEqual(render.safe_workers(8), 8)

    def test_low_memory_falls_back_to_serial(self):
        with patch.object(render, 'available_gb', return_value=4.0), \
             patch.object(render.os, 'cpu_count', return_value=64):
            self.assertEqual(render.safe_workers(8), 1)


if __name__ == '__main__':
    unittest.main()
