import asyncio

from eufy_security_api.api_client import ApiClient


def _new_client():
    client = object.__new__(ApiClient)
    client._on_error_callback = None
    return client


def test_on_close_ignores_cancelled_task():
    async def main():
        client = _new_client()
        errors = []
        client._on_error_callback = errors.append

        async def wait_forever():
            await asyncio.sleep(10)

        task = asyncio.create_task(wait_forever())
        await asyncio.sleep(0)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        client._on_close(task)
        return errors

    assert asyncio.run(main()) == []


def test_on_close_still_reports_failed_task():
    async def main():
        client = _new_client()
        errors = []
        client._on_error_callback = errors.append

        async def boom():
            raise RuntimeError("boom")

        task = asyncio.create_task(boom())
        try:
            await task
        except RuntimeError:
            pass

        try:
            client._on_close(task)
        except RuntimeError as exc:
            assert str(exc) == "boom"
        else:
            raise AssertionError("expected RuntimeError to be re-raised")
        assert errors == [task]

    asyncio.run(main())
