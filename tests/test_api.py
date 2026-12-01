import base64
import json
from django.test import Client, TestCase, override_settings

from apps.llm_registry.client import parse_byok_header
from apps.llm_registry.crypto import decrypt_secret, encrypt_secret, mask_secret
from apps.llm_registry.models import UserLLMProfile


@override_settings(GAMEHELPER_FORCE_DEMO_SIMULATOR=True)
class ApiAndPagesTests(TestCase):
    def setUp(self):
        self.client = Client()

    def test_pages_and_health(self):
        self.assertEqual(self.client.get("/health/").status_code, 200)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/eval/").status_code, 200)
        self.assertEqual(self.client.get("/models/").status_code, 200)

    def test_eval_lab_run_and_downloads(self):
        resp = self.client.post(
            "/api/eval/run/",
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["cases_evaluated"], 3)
        self.assertEqual(data["runs_total"], 9)
        self.assertEqual(len(data["details"]), 9)

        csv_resp = self.client.get("/api/eval/download/csv/")
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("multi_model_parallel", csv_resp.content.decode("utf-8"))

        md_resp = self.client.get("/api/eval/download/md/")
        self.assertEqual(md_resp.status_code, 200)
        self.assertIn("人工盲测评分模板", md_resp.content.decode("utf-8"))

    def test_demo_load_endpoints_and_pages(self):
        for slug in ("magic-sharehouse-v1", "magic-sharehouse-v2", "compare-three-ideas"):
            resp = self.client.post(f"/api/demo/load/{slug}/")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertIn("run_id", data)
            page_resp = self.client.get(data["redirect_url"])
            self.assertEqual(page_resp.status_code, 200)
            # Detail API check
            detail = self.client.get(f"/api/reviews/{data['run_id']}/")
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.json()["status"], "completed")

    def test_full_rest_and_sse_lifecycle(self):
        # 1. Create project
        p_resp = self.client.post(
            "/api/projects/",
            data=json.dumps(
                {
                    "title": "API 端到端测试项目",
                    "mode": "single",
                    "team_size": 2,
                    "dev_days": 10,
                    "target_platform": "Web",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(p_resp.status_code, 201)
        project_id = p_resp.json()["id"]

        # 2. Submit version
        v_resp = self.client.post(
            f"/api/projects/{project_id}/versions/",
            data=json.dumps({"raw_content": "做一个有记忆的魔法合租经营游戏"}),
            content_type="application/json",
        )
        self.assertEqual(v_resp.status_code, 201)
        version_id = v_resp.json()["id"]
        self.assertEqual(v_resp.json()["input_type"], "pitch")

        # 3. Clarify check + save answers
        c_resp = self.client.post(
            f"/api/versions/{version_id}/clarify/",
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(c_resp.status_code, 200)
        self.assertTrue(c_resp.json()["need_clarification"])

        a_resp = self.client.post(
            f"/api/versions/{version_id}/clarify/",
            data=json.dumps({"answers": [{"q": "核心循环？", "a": "两位租客夜间冲突调停"}]}),
            content_type="application/json",
        )
        self.assertEqual(a_resp.status_code, 200)
        self.assertTrue(a_resp.json()["saved"])

        # 4. Trigger sync review
        r_resp = self.client.post(
            f"/api/projects/{project_id}/reviews/",
            data=json.dumps({"version_ids": [version_id], "sync": True}),
            content_type="application/json",
        )
        self.assertEqual(r_resp.status_code, 201)
        run_id = r_resp.json()["run_id"]
        self.assertEqual(r_resp.json()["status"], "completed")

        # 5. SSE stream replays completed event cleanly
        sse_resp = self.client.get(f"/api/reviews/{run_id}/stream/")
        self.assertEqual(sse_resp.status_code, 200)
        self.assertEqual(sse_resp["Content-Type"], "text/event-stream")
        body = b"".join(sse_resp.streaming_content).decode("utf-8")
        self.assertIn("event: completed", body)

        # 6. Checklist persistence + Markdown report export
        chk_resp = self.client.patch(
            f"/api/reviews/{run_id}/checklist/",
            data=json.dumps({"done_indices": [0, 2]}),
            content_type="application/json",
        )
        self.assertEqual(chk_resp.status_code, 200)
        self.assertEqual(chk_resp.json()["done_indices"], [0, 2])

        md_resp = self.client.get(f"/api/reviews/{run_id}/export.md")
        self.assertEqual(md_resp.status_code, 200)
        md_text = md_resp.content.decode("utf-8")
        self.assertIn("# GameHelper 立项评审报告", md_text)
        self.assertIn("- [x] ", md_text)

        # 7. Delete project cleanly
        del_resp = self.client.delete(f"/api/projects/{project_id}/")
        self.assertEqual(del_resp.status_code, 200)
        self.assertTrue(del_resp.json()["deleted"])

    def test_diff_markdown_export_and_model_smoke_test(self):
        # Load v2 diff demo & export diff.md
        load_resp = self.client.post("/api/demo/load/magic-sharehouse-v2/")
        self.assertEqual(load_resp.status_code, 200)
        run_id = load_resp.json()["run_id"]

        diff_md = self.client.get(f"/api/reviews/{run_id}/diff.md")
        self.assertEqual(diff_md.status_code, 200)
        text = diff_md.content.decode("utf-8")
        self.assertIn("GameHelper 改稿复评 Diff", text)
        self.assertIn("Resolved", text)

        # Create, smoke-test, and delete a custom LLM profile
        create_p = self.client.post(
            "/api/models/profile/",
            data=json.dumps(
                {
                    "name": "Test Custom Profile",
                    "provider": "openai_compatible",
                    "base_url": "https://api.example.com/v1",
                    "model_name": "test-model",
                    "api_key_env": "NON_EXISTENT_TEST_KEY",
                    "default_role": "gameplay",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(create_p.status_code, 201)
        pid = create_p.json()["id"]

        smoke = self.client.post(f"/api/models/profile/{pid}/test/")
        self.assertEqual(smoke.status_code, 200)
        self.assertFalse(smoke.json()["ok"])  # missing env key cleanly reported

        delete_p = self.client.delete(f"/api/models/profile/{pid}/")
        self.assertEqual(delete_p.status_code, 200)
        self.assertTrue(delete_p.json()["deleted"])

    def test_auth_privacy_isolation_encrypted_vault_and_byok(self):
        # 1. Crypto unit check
        secret = "sk-super-secret-value-9988"
        cipher = encrypt_secret(secret)
        self.assertNotIn(secret, cipher)
        self.assertEqual(decrypt_secret(cipher), secret)
        self.assertEqual(mask_secret(secret), "sk-s****9988")

        # 2. Guest creates a draft, then registers as Alice -> auto-adopted
        alice = Client()
        guest_proj = alice.post(
            "/api/projects/",
            data=json.dumps({"title": "Alice 秘密策划案", "mode": "single"}),
            content_type="application/json",
        )
        self.assertEqual(guest_proj.status_code, 201)
        alice_proj_id = guest_proj.json()["id"]

        reg_a = alice.post(
            "/api/auth/register/",
            data=json.dumps({"username": "alice_dev", "password": "password123"}),
            content_type="application/json",
        )
        self.assertEqual(reg_a.status_code, 201)
        self.assertEqual(reg_a.json()["adopted_projects"], 1)

        # Alice saves encrypted API Key to cloud vault
        save_key = alice.post(
            "/api/models/user-profile/",
            data=json.dumps(
                {
                    "name": "Alice DeepSeek",
                    "base_url": "https://api.deepseek.com/v1",
                    "model_name": "deepseek-chat",
                    "api_key": secret,
                    "default_role": "gameplay",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(save_key.status_code, 201)
        self.assertEqual(save_key.json()["masked_api_key"], "sk-s****9988")
        up = UserLLMProfile.objects.get(id=save_key.json()["id"])
        self.assertNotIn(secret, up.encrypted_api_key)
        self.assertEqual(up.resolve_api_key(), secret)

        # 3. Bob registers and CANNOT see or touch Alice's project or key vault
        bob = Client()
        reg_b = bob.post(
            "/api/auth/register/",
            data=json.dumps({"username": "bob_dev", "password": "password123"}),
            content_type="application/json",
        )
        self.assertEqual(reg_b.status_code, 201)

        bob_projects = bob.get("/api/projects/").json()["projects"]
        self.assertNotIn(alice_proj_id, [p["id"] for p in bob_projects])
        self.assertEqual(
            bob.post(
                f"/api/projects/{alice_proj_id}/versions/",
                data=json.dumps({"raw_content": "hack"}),
                content_type="application/json",
            ).status_code,
            403,
        )
        self.assertEqual(bob.delete(f"/api/projects/{alice_proj_id}/").status_code, 403)
        self.assertEqual(bob.delete(f"/api/models/user-profile/{up.id}/").status_code, 404)

        # 4. Browser BYOK header parsing (zero DB persistence)
        byok_payload = {
            "enabled": True,
            "primary": {
                "base_url": "https://api.deepseek.com",
                "model_name": "deepseek-chat",
                "api_key": "sk-byok-demo-key",
            },
        }
        b64_hdr = base64.b64encode(json.dumps(byok_payload).encode("utf-8")).decode("ascii")

        class DummyReq:
            headers = {"X-GH-BYOK-Config": b64_hdr}

        parsed = parse_byok_header(DummyReq())
        self.assertIn("gameplay", parsed)
        self.assertIn("feasibility", parsed)
        self.assertEqual(parsed["gameplay"].base_url, "https://api.deepseek.com/v1")
        self.assertEqual(parsed["gameplay"].resolve_api_key(), "sk-byok-demo-key")
