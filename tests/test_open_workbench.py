from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import open_workbench


class WorkbenchLauncherTest(unittest.TestCase):
    def test_timed_out_connection_can_be_tried_without_replacing_a_listening_service(self):
        with patch.object(open_workbench, "HTTPConnection") as connection:
            connection.return_value.connect.side_effect = TimeoutError
            self.assertEqual(open_workbench.probe(9200), "free")

            connection.return_value.connect.side_effect = None
            connection.return_value.getresponse.side_effect = TimeoutError
            self.assertEqual(open_workbench.probe(9200), "occupied")

    def test_reuses_a_running_workbench_before_starting_on_a_free_port(self):
        with patch.object(open_workbench, "probe", side_effect=["free", "occupied", "ready"]), \
                patch.object(open_workbench, "start") as start_server:
            url = open_workbench.ensure_workbench(9200)

        self.assertEqual(url, "http://127.0.0.1:9202/")
        start_server.assert_not_called()

    def test_starts_on_next_free_port_and_waits_for_its_health_check(self):
        polls_since_start = None

        def probe(port):
            nonlocal polls_since_start
            if port != 9201:
                return "occupied"
            if polls_since_start is None:
                return "free"
            polls_since_start += 1
            return "ready" if polls_since_start == 2 else "free"

        def start(_port):
            nonlocal polls_since_start
            polls_since_start = 0
            return SimpleNamespace(poll=lambda: None)

        with patch.object(open_workbench, "probe", side_effect=probe), \
                patch.object(open_workbench, "start", side_effect=start) as start_server, \
                patch.object(open_workbench, "sleep"):
            url = open_workbench.ensure_workbench(9200)

        self.assertEqual(url, "http://127.0.0.1:9201/")
        start_server.assert_called_once_with(9201)

    def test_prints_the_ready_url_and_only_skips_opening_with_no_open(self):
        url = "http://127.0.0.1:9201/"
        for flags in ([], ["--no-open"]):
            with self.subTest(flags=flags):
                output = StringIO()
                with patch.object(open_workbench.sys, "argv", ["open_workbench.py", "--port", "9200", *flags]), \
                        patch.object(open_workbench, "ensure_workbench", return_value=url) as ensure, \
                        patch.object(open_workbench.webbrowser, "open", return_value=True) as open_browser, \
                        redirect_stdout(output):
                    result = open_workbench.main()

                self.assertEqual(result, 0)
                self.assertEqual(output.getvalue().strip(), url)
                ensure.assert_called_once_with(9200)
                if flags:
                    open_browser.assert_not_called()
                else:
                    open_browser.assert_called_once_with(url)


if __name__ == "__main__":
    unittest.main()
