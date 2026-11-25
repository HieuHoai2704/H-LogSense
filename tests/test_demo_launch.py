"""The demo command starts the job and ingestion workers next to the app and stops them with it (no Docker)."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from scripts.run import demo


class DemoLaunchTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        state = patch.object(demo, "STATE", Path(folder.name))
        state.start()
        self.addCleanup(state.stop)

    def launch(self, *, running=None, app=None):
        worker = MagicMock()
        with (
            patch("app.workbench.__main__.running_instance", return_value=running),
            patch.object(demo.subprocess, "Popen", return_value=worker) as popen,
            patch.object(demo.subprocess, "run", side_effect=app or [MagicMock(returncode=0)]) as run,
        ):
            code = demo.launch({"DATABASE_URL": "mysql+pymysql://demo"})
        return code, popen, run, worker

    def test_workers_run_while_the_app_runs_and_stop_with_it(self):
        code, popen, run, worker = self.launch()
        self.assertEqual(code, 0)
        modules = [call.args[0][1:] for call in popen.call_args_list]
        self.assertEqual(modules, [["-m", "scripts.run.worker"], ["-m", "scripts.run.ingestion_worker"]])
        for call in popen.call_args_list:
            self.assertEqual(call.kwargs["env"], {"DATABASE_URL": "mysql+pymysql://demo"})
        self.assertEqual(run.call_args.args[0][1:], ["-m", "app.workbench"])
        self.assertEqual(worker.terminate.call_count, 2)
        self.assertEqual(worker.wait.call_count, 2)

    def test_each_worker_writes_its_own_log(self):
        self.launch()
        self.assertTrue((demo.STATE / "worker.log").exists())
        self.assertTrue((demo.STATE / "ingestion.log").exists())

    def test_ctrl_c_still_stops_the_workers(self):
        code, _popen, _run, worker = self.launch(app=KeyboardInterrupt())
        self.assertEqual(code, 0)
        self.assertEqual(worker.terminate.call_count, 2)

    def test_a_second_launch_only_reopens_the_browser(self):
        code, popen, run, _worker = self.launch(running="http://127.0.0.1:1/#workbench=token")
        self.assertEqual(code, 0)
        popen.assert_not_called()
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
