from core_case import CoreCase
from app.core.model import Outcome, Phase

class ErrorReportingTests(CoreCase):
    async def test_missing_config_emits_one_structured_error_without_native_operations(self):
        result=await self.core.run()
        self.assertFalse(result.started)
        self.assertEqual(result.code,"INVALID_CONFIG")
        self.assertEqual(len(self.data("error")),1)
        self.assertFalse(self.native.mock_calls)
        self.assertEqual(Phase.IDLE,self.core.status().phase)
        with self.repo.execution("A"):
            pass

    async def test_resource_load_failure_reports_location_once_and_releases(self):
        self.write()
        self.native.load_resource.return_value=False
        result=await self.core.run()
        self.assertEqual(result.code,"RESOURCE_LOAD_FAILED")
        self.assertIn("bundle A",result.detail)
        self.assertEqual(len(self.data("error")),1)
        self.native.release.assert_called_once()
        self.native.run_task.assert_not_called()

    async def test_cleanup_error_is_separate_and_prevents_reuse(self):
        self.write()
        self.native.release.side_effect=RuntimeError("details with secret")
        result=await self.core.run()
        self.assertEqual(Outcome.SUCCEEDED,result.tasks[0].outcome)
        self.assertFalse(result.ok)
        self.assertEqual(("RELEASE_FAILED",),result.cleanup_errors)
        self.assertNotIn("secret",repr(result))
        self.assertEqual((await self.core.run()).code,"CLOSED")

    async def test_observer_failure_does_not_turn_success_into_execution_failure(self):
        self.write()
        def broken(event):
            raise RuntimeError("observer failed")
        self.assertTrue((await self.make_core(on_event=broken).run()).ok)
