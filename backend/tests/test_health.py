from unittest import IsolatedAsyncioTestCase

import httpx

from app.main import app


class HealthTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_health_returns_ok(self) -> None:
        response = await self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    async def test_unsupported_method(self) -> None:
        response = await self.client.post("/health")
        self.assertEqual(response.status_code, 405)
        self.assertIn("GET", response.headers["allow"])
        self.assertEqual(response.json()["detail"], "Метод запроса не поддерживается.")

    async def test_unknown_path(self) -> None:
        response = await self.client.get("/unknown")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Ресурс не найден.")
