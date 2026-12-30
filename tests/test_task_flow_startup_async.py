import asyncio
import threading
from unittest.mock import patch

from core_case import CoreCase
from app.core.model import Outcome, RunMode
from app.core.utils.resource_run_confirm import is_resource_run_acknowledged


class TaskFlowStartupTests(CoreCase):
    async def test_unattended_run_requires_decision_before_device_and_telemetry(self):
        self.write(trusted=False)
        with patch("app.core.runner.run.TelemetryService") as sdk:
            result=await self.core.run()
        self.assertEqual("NEEDS_CONFIRMATION",result.code)
        sdk.assert_not_called()
        self.assertFalse(self.native.mock_calls)
        self.assertFalse((self.root/"config/config.json").exists())

    async def test_rejected_decision_and_expired_confirmation(self):
        self.write(trusted=False)
        async def reject(_):return False
        async def hang(_):await asyncio.Future()
        self.assertEqual("RESOURCE_REJECTED",(await self.make_core(interact=reject).run()).code)
        timeout=self.make_core(interact=hang,confirmation_timeout=0.05)
        self.assertEqual("CONFIRMATION_TIMEOUT",(await timeout.run()).code)
        self.assertFalse(is_resource_run_acknowledged({"name":"project A"},self.root))

    async def test_accept_once_and_reuse_in_different_core(self):
        self.write(trusted=False)
        seen=[]
        async def accept(req):
            seen.append(req)
            return True
        result=await self.make_core(interact=accept).run()
        self.assertTrue(result.ok)
        self.assertEqual("A",seen[0].config_id)
        self.assertEqual(result.run_id,seen[0].run_id)
        self.assertTrue((await self.core.run()).ok)
        self.assertEqual(1,len(seen))

    async def test_busy_run_never_interacts_and_cancel_releases_lock(self):
        self.write(trusted=False)
        started=asyncio.Event()
        async def ask(_):
            started.set()
            await asyncio.Future()
        core=self.make_core(interact=ask)
        job=asyncio.create_task(core.run())
        await asyncio.wait_for(started.wait(),3)
        run_id=core.status().run_id
        for mode in (RunMode(),RunMode(task_id="T"),RunMode(start_from="T")):
            self.assertEqual("CONFIG_BUSY",(await self.core.run(mode)).code)
        self.assertFalse(self.native.mock_calls)
        self.assertIsNone(await core.stop("stale-run"))
        self.assertFalse(job.done())
        await core.stop(run_id)
        self.assertEqual(Outcome.CANCELLED,(await job).outcome)
        self.assertEqual("NEEDS_CONFIRMATION",(await self.core.run()).code)

    async def test_resource_and_agent_setup_off_loop_and_in_order(self):
        self.write()
        host=threading.get_ident()
        recorded=[]
        def record(label):
            def catch(*args):
                recorded.append((label,threading.get_ident()))
                return True
            return catch
        for method in ("load_resource","connect_custom_controller","start_agents","wait_stopped"):
            getattr(self.native,method).side_effect=record(method)
        result=await self.core.run()
        self.assertTrue(result.ok)
        self.assertEqual(["load_resource","connect_custom_controller","start_agents","wait_stopped"],
                         [label for label,_ in recorded])
        self.assertTrue(all(t!=host for _,t in recorded))

    async def test_stop_during_resource_load_avoids_agent_start_and_holds_lock(self):
        self.write()
        start,release=threading.Event(),threading.Event()
        self.native.load_resource.side_effect=lambda *_: (start.set(),release.wait(3))[1]
        job=asyncio.create_task(self.core.run())
        await self.wait_for(start)
        stop=asyncio.create_task(self.core.stop())
        await asyncio.sleep(0)
        try:
            self.assertEqual("CONFIG_BUSY",(await self.make_core().run()).code)
            self.native.release.assert_not_called()
            self.native.screencap_test.assert_not_called()
        finally:
            release.set()
        self.assertEqual(Outcome.CANCELLED,(await job).outcome)
        await stop
        self.native.start_agents.assert_not_called()
        self.native.connect_custom_controller.assert_not_called()
        self.native.run_task.assert_not_called()
        await self.core.close()
        await self.core.close()
        self.assertEqual("CLOSED",(await self.core.run()).code)
