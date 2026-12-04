import asyncio
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from app.services.post_call import run_post_call_jobs


class PostCallWorkerTests(IsolatedAsyncioTestCase):
    async def test_sync_database_work_runs_off_the_http_event_loop(self):
        http_thread = threading.get_ident()
        loop = asyncio.get_running_loop()
        completed = loop.create_future()

        async def job():
            loop.call_soon_threadsafe(completed.set_result, threading.get_ident())
            return False

        with patch("app.services.post_call.process_next_job", new=job):
            worker = asyncio.create_task(run_post_call_jobs())
            try:
                self.assertNotEqual(await asyncio.wait_for(completed, timeout=2), http_thread)
            finally:
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker
