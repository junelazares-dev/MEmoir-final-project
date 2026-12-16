import os
import re
import tempfile
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app


class FakeModels:
    def __init__(self):
        self.calls = []
        self.response_text = "A short reflection."

    def generate_content(self, model, contents, config=None):
        self.calls.append({"model": model, "contents": contents, "config": config})
        return SimpleNamespace(text=self.response_text)


class MemoirAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.models = FakeModels()
        self.env = patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp_dir.cleanup)
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-session-secret",
            "DATABASE": os.path.join(self.temp_dir.name, "test.sqlite3"),
            "GENAI_CLIENT": SimpleNamespace(models=self.models),
        })
        self.client = self.app.test_client()

    def signup(self, email="writer@example.com"):
        return self.client.post("/api/signup", json={
            "name": "Memoir Writer",
            "email": email,
            "password": "prototype-pass-123",
        })

    def accept_ai_terms(self):
        response = self.client.post("/api/ai/terms-consent", json={"accepted": True})
        self.assertEqual(response.status_code, 200)

    def save_memory(self, title, text, ai_allowed, collection="Little things", legacy_asker_ids=None):
        body = {
            "title": title,
            "date": "2026-01-01",
            "text": text,
            "content": "<p>" + text + "</p>",
            "collection": collection,
            "tags": [],
            "aiAllowed": ai_allowed,
        }
        if legacy_asker_ids is not None:
            body["legacyAskerIds"] = legacy_asker_ids
        return self.client.post("/api/memories", json=body)

    def sign_in(self, email):
        return self.client.post("/api/signin", json={
            "email": email,
            "password": "prototype-pass-123",
        })

    def create_account_and_return_to(self, email, return_email):
        self.client.post("/api/signout")
        response = self.signup(email)
        self.assertEqual(response.status_code, 201)
        self.client.post("/api/signout")
        response = self.sign_in(return_email)
        self.assertEqual(response.status_code, 200)

    def test_password_is_required_and_verified(self):
        invalid_signup = self.client.post("/api/signup", json={
            "name": "Memoir Writer",
            "email": "writer@example.com",
            "password": "abcd1",
        })
        self.assertEqual(invalid_signup.status_code, 400)
        response = self.signup()
        self.assertEqual(response.status_code, 201)
        self.client.post("/api/signout")
        bad_login = self.client.post("/api/signin", json={
            "email": "writer@example.com",
            "password": "wrong-password",
        })
        self.assertEqual(bad_login.status_code, 401)
        good_login = self.client.post("/api/signin", json={
            "email": "writer@example.com",
            "password": "prototype-pass-123",
            "remember": True,
        })
        self.assertEqual(good_login.status_code, 200)
        with self.client.session_transaction() as signed_in_session:
            self.assertTrue(signed_in_session.permanent)

    def test_six_character_password_is_accepted(self):
        response = self.client.post("/api/signup", json={
            "name": "Memoir Writer",
            "email": "six-character@example.com",
            "password": "abcdef",
        })

        self.assertEqual(response.status_code, 201)

    def test_password_reset_link_is_one_time_and_updates_password(self):
        self.assertEqual(self.signup().status_code, 201)
        with self.assertLogs(self.app.logger, level="INFO") as captured:
            response = self.client.post("/api/password-reset", json={
                "email": "writer@example.com",
            })
        self.assertEqual(response.status_code, 200)
        token_match = re.search(r"token=([A-Za-z0-9_-]+)", "\n".join(captured.output))
        self.assertIsNotNone(token_match)
        token = token_match.group(1)

        reset = self.client.post("/api/password-reset/confirm", json={
            "token": token,
            "password": "new-prototype-pass-456",
        })
        self.assertEqual(reset.status_code, 200)
        replay = self.client.post("/api/password-reset/confirm", json={
            "token": token,
            "password": "another-prototype-pass-789",
        })
        self.assertEqual(replay.status_code, 400)
        old_login = self.client.post("/api/signin", json={
            "email": "writer@example.com",
            "password": "prototype-pass-123",
        })
        new_login = self.client.post("/api/signin", json={
            "email": "writer@example.com",
            "password": "new-prototype-pass-456",
        })
        self.assertEqual(old_login.status_code, 401)
        self.assertEqual(new_login.status_code, 200)

    def test_only_opted_in_memories_are_sent_to_gemini(self):
        self.assertEqual(self.signup().status_code, 201)
        self.accept_ai_terms()
        self.assertEqual(self.save_memory("Shared memory", "The garden was peaceful.", True).status_code, 201)
        self.assertEqual(self.save_memory("Private memory", "A private detail stays here.", False).status_code, 201)

        response = self.client.post("/api/ai/reflection", json={"prompt": "joy"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.models.calls), 1)
        prompt = self.models.calls[0]["contents"]
        self.assertIn("The garden was peaceful.", prompt)
        self.assertNotIn("A private detail stays here.", prompt)
        self.assertEqual(response.get_json()["sources"], [
            {"title": "Shared memory", "date": "2026-01-01"},
        ])

    def test_no_opted_in_memories_skips_gemini(self):
        self.assertEqual(self.signup().status_code, 201)
        self.accept_ai_terms()

        response = self.client.post("/api/ai/reflection", json={"prompt": "joy"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.models.calls, [])
        self.assertEqual(response.get_json()["sources"], [])

    def test_reflection_for_selected_memory_sends_only_that_shared_memory(self):
        self.assertEqual(self.signup().status_code, 201)
        self.accept_ai_terms()
        selected_id = self.save_memory("Selected memory", "The garden felt peaceful.", True).get_json()["id"]
        self.assertEqual(self.save_memory("Other shared memory", "A different shared moment.", True).status_code, 201)

        response = self.client.post("/api/ai/reflection", json={
            "prompt": "recent",
            "memoryId": selected_id,
        })

        self.assertEqual(response.status_code, 200)
        self.assertIn("The garden felt peaceful.", self.models.calls[0]["contents"])
        self.assertNotIn("A different shared moment.", self.models.calls[0]["contents"])
        self.assertEqual(response.get_json()["sources"], [
            {"title": "Selected memory", "date": "2026-01-01"},
        ])

    def test_reflection_accepts_a_custom_question_scoped_to_a_collection(self):
        self.assertEqual(self.signup().status_code, 201)
        self.accept_ai_terms()
        self.assertEqual(self.save_memory(
            "Sunday walk", "We walked beside the river together.", True, "Weekend Rituals"
        ).status_code, 201)
        self.assertEqual(self.save_memory(
            "Quiet morning", "I enjoyed coffee by the window.", True
        ).status_code, 201)
        self.assertEqual(self.save_memory(
            "Private note", "This private detail must stay out.", False, "Weekend Rituals"
        ).status_code, 201)

        response = self.client.post("/api/ai/reflection", json={
            "prompt": "What did I enjoy during our weekend walks?",
            "collection": "Weekend Rituals",
        })

        self.assertEqual(response.status_code, 200)
        request_prompt = self.models.calls[0]["contents"]
        self.assertIn("What did I enjoy during our weekend walks?", request_prompt)
        self.assertIn("We walked beside the river together.", request_prompt)
        self.assertNotIn("I enjoyed coffee by the window.", request_prompt)
        self.assertNotIn("This private detail must stay out.", request_prompt)
        self.assertEqual(response.get_json()["sources"], [
            {"title": "Sunday walk", "date": "2026-01-01"},
        ])

    def test_reflection_rejects_a_selected_private_or_other_users_memory(self):
        self.assertEqual(self.signup("first@example.com").status_code, 201)
        private_id = self.save_memory("Private memory", "This stays private.", False).get_json()["id"]
        shared_id = self.save_memory("Shared memory", "Only the owner can request this.", True).get_json()["id"]
        self.client.post("/api/signout")
        self.assertEqual(self.signup("second@example.com").status_code, 201)
        self.accept_ai_terms()

        for memory_id in (private_id, shared_id):
            with self.subTest(memory_id=memory_id):
                response = self.client.post("/api/ai/reflection", json={
                    "prompt": "recent",
                    "memoryId": memory_id,
                })
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.models.calls, [])

    def test_reflection_requires_persisted_terms_consent(self):
        self.assertEqual(self.signup().status_code, 201)
        self.assertEqual(self.save_memory("Shared memory", "The garden felt peaceful.", True).status_code, 201)

        invalid_consent = self.client.post("/api/ai/terms-consent", json={"accepted": False})
        rejected = self.client.post("/api/ai/reflection", json={"prompt": "recent"})
        self.assertEqual(invalid_consent.status_code, 400)
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(self.models.calls, [])

        consent = self.client.post("/api/ai/terms-consent", json={"accepted": True})
        accepted = self.client.post("/api/ai/reflection", json={"prompt": "recent"})

        self.assertEqual(consent.status_code, 200)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(len(self.models.calls), 1)

    def test_ai_terms_consent_persists_across_signin(self):
        self.assertEqual(self.signup().status_code, 201)
        self.assertFalse(self.client.get("/api/state").get_json()["user"]["aiTermsAccepted"])
        self.accept_ai_terms()
        self.client.post("/api/signout")

        login = self.client.post("/api/signin", json={
            "email": "writer@example.com",
            "password": "prototype-pass-123",
        })

        self.assertTrue(login.get_json()["user"]["aiTermsAccepted"])
        self.assertTrue(self.client.get("/api/state").get_json()["user"]["aiTermsAccepted"])

    def test_memory_persists_after_reopening_the_app(self):
        self.assertEqual(self.signup().status_code, 201)
        self.assertEqual(self.save_memory("A saved memory", "A test entry that should persist.", False).status_code, 201)

        reopened_app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-session-secret",
            "DATABASE": os.path.join(self.temp_dir.name, "test.sqlite3"),
        })
        reopened_client = reopened_app.test_client()
        login = reopened_client.post("/api/signin", json={
            "email": "writer@example.com",
            "password": "prototype-pass-123",
        })
        state = reopened_client.get("/api/state")

        self.assertEqual(login.status_code, 200)
        self.assertEqual(state.status_code, 200)
        self.assertEqual(state.get_json()["memories"][0]["text"], "A test entry that should persist.")

    def test_guided_writing_uses_only_the_submitted_idea(self):
        self.assertEqual(self.signup().status_code, 201)
        self.assertEqual(self.save_memory("Private diary entry", "A private detail never sent to AI.", True).status_code, 201)
        self.models.response_text = (
            '{"writing_prompt":"What are you feeling as you think about that walk?",'
            '"expanded_idea":"Explore the idea in your own words."}'
        )

        response = self.client.post("/api/ai/guided-writing", json={"idea": "A rainy day walk"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "writing_prompt": "What are you feeling as you think about that walk?",
            "expanded_idea": "Explore the idea in your own words.",
        })
        prompt = self.models.calls[0]["contents"]
        self.assertIn("A rainy day walk", prompt)
        self.assertNotIn("A private detail never sent to AI.", prompt)
        self.assertIn("ask one gentle open-ended question", prompt)
        self.assertIn("Do not give advice", prompt)
        self.assertIn("the user's first-person voice (I/me/my)", prompt)
        self.assertIn("instead of inventing a specific emotion", prompt)
        self.assertEqual(self.models.calls[0]["config"].response_mime_type, "application/json")

    def test_guided_writing_can_return_advice_when_requested(self):
        self.assertEqual(self.signup().status_code, 201)
        self.models.response_text = (
            '{"writing_prompt":"Consider taking a little time to decide what feels right for you.",'
            '"expanded_idea":"I want to give myself space to understand what I need."}'
        )

        response = self.client.post("/api/ai/guided-writing", json={
            "idea": "I feel uncertain about a decision",
            "mode": "advice",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "writing_prompt": "Consider taking a little time to decide what feels right for you.",
            "expanded_idea": "I want to give myself space to understand what I need.",
        })
        prompt = self.models.calls[0]["contents"]
        self.assertIn("offer brief, supportive, practical advice directly to the user", prompt)
        self.assertNotIn("Do not give advice", prompt)

    def test_guided_writing_rejects_an_unknown_mode(self):
        self.assertEqual(self.signup().status_code, 201)

        for invalid_mode in ("unrecognized", []):
            with self.subTest(mode=invalid_mode):
                response = self.client.post("/api/ai/guided-writing", json={
                    "idea": "A rainy day walk",
                    "mode": invalid_mode,
                })
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.models.calls, [])

    def test_guided_writing_can_generate_a_prompt_without_an_idea(self):
        self.assertEqual(self.signup().status_code, 201)
        self.models.response_text = (
            '{"writing_prompt":"What small detail do you remember clearly?",'
            '"expanded_idea":"Start with [a place], [a sound], or [a person]."}'
        )

        response = self.client.post("/api/ai/guided-writing", json={"idea": ""})

        self.assertEqual(response.status_code, 200)
        self.assertIn("(No idea supplied)", self.models.calls[0]["contents"])
        self.assertEqual(response.get_json()["writing_prompt"], "What small detail do you remember clearly?")

    def test_guided_writing_requires_signin_and_limits_idea_length(self):
        unauthenticated = self.client.post("/api/ai/guided-writing", json={"idea": ""})
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(self.signup().status_code, 201)

        too_long = self.client.post("/api/ai/guided-writing", json={"idea": "x" * 2001})

        self.assertEqual(too_long.status_code, 400)
        self.assertEqual(self.models.calls, [])

    def test_users_cannot_read_or_edit_another_users_memories(self):
        self.assertEqual(self.signup("first@example.com").status_code, 201)
        memory_id = self.save_memory("First user's memory", "Only for the first user.", False).get_json()["id"]
        self.client.post("/api/signout")
        self.assertEqual(self.signup("second@example.com").status_code, 201)

        state = self.client.get("/api/state").get_json()
        update = self.client.put("/api/memories/" + memory_id, json={
            "title": "Changed",
            "date": "2026-01-01",
            "text": "Changed text",
            "content": "<p>Changed text</p>",
            "collection": "Little things",
            "tags": [],
            "aiAllowed": True,
        })

        self.assertEqual(state["memories"], [])
        self.assertEqual(update.status_code, 404)

    def test_legacy_access_shares_only_selected_memories_with_the_registered_asker(self):
        self.assertEqual(self.signup("owner@example.com").status_code, 201)
        selected_id = self.save_memory("Shared entry", "Only this chosen moment.", False).get_json()["id"]
        private_id = self.save_memory("Private entry", "This entry is not selected.", False).get_json()["id"]
        self.client.post("/api/signout")
        self.assertEqual(self.signup("other-owner@example.com").status_code, 201)
        foreign_id = self.save_memory("Another owner's entry", "Not grantable by this owner.", False).get_json()["id"]
        self.client.post("/api/signout")
        self.assertEqual(self.sign_in("owner@example.com").status_code, 200)
        self.client.post("/api/signout")
        self.assertEqual(self.signup("asker@example.com").status_code, 201)
        self.client.post("/api/signout")
        self.assertEqual(self.sign_in("owner@example.com").status_code, 200)

        added = self.client.post("/api/legacy/askers", json={"email": "asker@example.com"})
        self.assertEqual(added.status_code, 201)
        asker_id = added.get_json()["asker"]["id"]
        foreign_access = self.client.put(
            "/api/legacy/askers/" + str(asker_id) + "/access",
            json={"memoryIds": [foreign_id]},
        )
        self.assertEqual(foreign_access.status_code, 400)
        access = self.client.put(
            "/api/legacy/askers/" + str(asker_id) + "/access",
            json={"memoryIds": [selected_id]},
        )
        self.assertEqual(access.status_code, 200)

        self.assertEqual(self.sign_in("asker@example.com").status_code, 200)
        shared = self.client.get("/api/legacy/shared").get_json()["memories"]
        self.assertEqual([memory["id"] for memory in shared], [selected_id])
        self.assertNotEqual(shared[0]["id"], private_id)

        self.assertEqual(self.client.post("/api/signout").status_code, 200)
        self.assertEqual(self.signup("stranger@example.com").status_code, 201)
        self.assertEqual(self.client.get("/api/legacy/shared").get_json()["memories"], [])

    def test_legacy_scheduled_release_and_revocation_are_enforced(self):
        self.assertEqual(self.signup("owner@example.com").status_code, 201)
        memory_id = self.save_memory("A future memory", "Shared on the chosen date.", False).get_json()["id"]
        self.create_account_and_return_to("asker@example.com", "owner@example.com")
        asker_id = self.client.post(
            "/api/legacy/askers", json={"email": "asker@example.com"}
        ).get_json()["asker"]["id"]
        self.client.put(
            "/api/legacy/askers/" + str(asker_id) + "/access",
            json={"memoryIds": [memory_id]},
        )
        future_date = (date.today() + timedelta(days=1)).isoformat()
        scheduled = self.client.put(
            "/api/legacy/askers/" + str(asker_id) + "/schedule",
            json={"enabled": True, "releaseDate": future_date},
        )
        self.assertEqual(scheduled.status_code, 200)

        self.assertEqual(self.sign_in("asker@example.com").status_code, 200)
        self.assertEqual(self.client.get("/api/legacy/shared").get_json()["memories"], [])
        self.assertEqual(self.sign_in("owner@example.com").status_code, 200)
        released = self.client.put(
            "/api/legacy/askers/" + str(asker_id) + "/schedule",
            json={"enabled": True, "releaseDate": date.today().isoformat()},
        )
        self.assertEqual(released.status_code, 200)
        self.assertEqual(self.sign_in("asker@example.com").status_code, 200)
        self.assertEqual(
            [memory["id"] for memory in self.client.get("/api/legacy/shared").get_json()["memories"]],
            [memory_id],
        )

        self.assertEqual(self.sign_in("owner@example.com").status_code, 200)
        revoked = self.client.delete("/api/legacy/askers/" + str(asker_id))
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(self.sign_in("asker@example.com").status_code, 200)
        self.assertEqual(self.client.get("/api/legacy/shared").get_json()["memories"], [])

    def test_memory_grants_are_persisted_and_only_registered_owner_askers_are_valid(self):
        self.assertEqual(self.signup("owner@example.com").status_code, 201)
        self.create_account_and_return_to("asker@example.com", "owner@example.com")
        asker_id = self.client.post(
            "/api/legacy/askers", json={"email": "asker@example.com"}
        ).get_json()["asker"]["id"]

        created = self.save_memory(
            "Granted at creation", "This memory is selected in the editor.", False,
            legacy_asker_ids=[asker_id],
        )
        self.assertEqual(created.status_code, 201)
        memory_id = created.get_json()["id"]
        askers = self.client.get("/api/legacy/askers").get_json()["askers"]
        self.assertEqual(askers[0]["memoryIds"], [memory_id])

        updated = self.client.put("/api/memories/" + memory_id, json={
            "title": "Granted at creation",
            "date": "2026-01-01",
            "text": "The permission can be removed in the editor.",
            "content": "<p>The permission can be removed in the editor.</p>",
            "collection": "Little things",
            "tags": [],
            "aiAllowed": False,
            "legacyAskerIds": [],
        })
        self.assertEqual(updated.status_code, 200)
        askers = self.client.get("/api/legacy/askers").get_json()["askers"]
        self.assertEqual(askers[0]["memoryIds"], [])

        invalid = self.save_memory(
            "Invalid grant", "An unrelated asker cannot be granted.", False,
            legacy_asker_ids=[asker_id + 9999],
        )
        self.assertEqual(invalid.status_code, 400)

    def test_legacy_askers_must_be_registered_unique_and_owner_managed(self):
        self.assertEqual(self.signup("owner@example.com").status_code, 201)
        self.assertEqual(
            self.client.post("/api/legacy/askers", json={"email": "owner@example.com"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/legacy/askers", json={"email": "missing@example.com"}).status_code,
            404,
        )
        self.create_account_and_return_to("asker@example.com", "owner@example.com")

        added = self.client.post("/api/legacy/askers", json={"email": "asker@example.com"})
        self.assertEqual(added.status_code, 201)
        asker_id = added.get_json()["asker"]["id"]
        duplicate = self.client.post("/api/legacy/askers", json={"email": "asker@example.com"})
        self.assertEqual(duplicate.status_code, 409)

        self.assertEqual(self.sign_in("asker@example.com").status_code, 200)
        revoke = self.client.delete("/api/legacy/askers/" + str(asker_id))
        update_access = self.client.put(
            "/api/legacy/askers/" + str(asker_id) + "/access",
            json={"memoryIds": []},
        )
        self.assertEqual(revoke.status_code, 404)
        self.assertEqual(update_access.status_code, 404)

    def test_pages_and_shared_scripts_are_served_from_one_origin(self):
        for path in (
            "/", "/signin.html", "/registration.html", "/dashboard.html", "/editor.html",
            "/forgot-password.html", "/reset-password.html", "/terms.html", "/privacy.html",
            "/client.js", "/dashboard.js", "/styles.css", "/manifest.webmanifest",
            "/memoir-icon.svg", "/sw.js",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                response.close()

    def test_privacy_and_terms_link_back_to_settings(self):
        for path in ("/privacy.html", "/terms.html"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(b'href="dashboard.html?view=settings">Back to Settings</a>', response.data)
                self.assertNotIn(b"Back to create account", response.data)
                response.close()

    def test_editor_collection_is_free_text(self):
        response = self.client.get("/editor.html")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="collection" type="text" maxlength="40"', response.data)
        self.assertIn(b'id="collection-options" role="listbox"', response.data)
        self.assertIn(b"createCollectionOption(name)", response.data)
        self.assertIn(b"data.collections=state.collections", response.data)
        self.assertNotIn(b'<select id="collection"', response.data)
        response.close()

    def test_editor_and_dashboard_expose_legacy_access_controls(self):
        editor = self.client.get("/editor.html")
        self.assertEqual(editor.status_code, 200)
        self.assertIn(b'id="legacy-asker-options"', editor.data)
        self.assertIn(b"legacyAskerIds:", editor.data)
        editor.close()

        dashboard = self.client.get("/dashboard.html")
        self.assertEqual(dashboard.status_code, 200)
        for control in (
            b'id="view-legacy"',
            b'id="legacy-asker-list"',
            b'id="legacy-memory-list"',
            b'id="legacy-release-date"',
            b'id="view-shared"',
            b'id="shared-memory-list"',
            b"does not create, replace, or modify a legally valid will",
        ):
            with self.subTest(control=control):
                self.assertIn(control, dashboard.data)
        dashboard.close()

    def test_settings_explains_ai_and_privacy_sharing(self):
        dashboard = self.client.get("/dashboard.html")
        self.assertEqual(dashboard.status_code, 200)
        for control in (
            b'id="settings-awareness-title"',
            b'id="ai-ack-status"',
            b'id="ai-enabled-count"',
            b'id="privacy-awareness-summary"',
            b'id="legacy-grant-count"',
            b'id="legacy-asker-count"',
            b'id="legacy-schedule-count"',
            b'href="privacy.html"',
            b'href="terms.html"',
            b"only memories marked",
        ):
            with self.subTest(control=control):
                self.assertIn(control, dashboard.data)
        dashboard.close()

        script = self.client.get("/dashboard.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn(b"loadSettingsAwareness", script.data)
        self.assertIn(b'"/api/legacy/policy"', script.data)
        script.close()

    def test_created_collection_is_available_to_new_memory(self):
        self.assertEqual(self.signup().status_code, 201)

        created = self.client.post("/api/collections", json={"name": "Weekend Rituals"})
        state = self.client.get("/api/state").get_json()

        self.assertEqual(created.status_code, 201)
        self.assertIn("Weekend Rituals", state["collections"])

    def test_collections_page_uses_chapter_cards(self):
        response = self.client.get("/dashboard.html")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"GIVE YOUR MEMORIES A HOME", response.data)
        self.assertIn(b"Chapters of your life.", response.data)
        self.assertIn(b'id="collection-subtitle"', response.data)
        self.assertIn(b'id="collection-list"', response.data)
        response.close()

    def test_memory_library_has_search_filter_sort_and_load_more_controls(self):
        response = self.client.get("/dashboard.html")

        self.assertEqual(response.status_code, 200)
        for control in (
            b'id="memory-search"',
            b'id="toggle-memory-filters"',
            b'id="memory-sort"',
            b'id="memory-filter-chips"',
            b'id="load-more-memories"',
        ):
            with self.subTest(control=control):
                self.assertIn(control, response.data)
        response.close()

    def test_dashboard_has_an_explicit_ai_terms_confirmation(self):
        response = self.client.get("/dashboard.html")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="ai-terms-overlay"', response.data)
        self.assertIn(b'id="ai-terms-check"', response.data)
        self.assertIn(b'id="ai-terms-continue" type="button" disabled', response.data)
        response.close()

    def test_dashboard_has_the_shared_memoir_ai_question_interface(self):
        response = self.client.get("/dashboard.html")

        self.assertEqual(response.status_code, 200)
        for control in (
            b'id="view-ai"',
            b'id="ai-sources"',
            b'id="ai-collections"',
            b'id="ai-question-form"',
            b'placeholder="Ask anything about your memories..."',
            b'data-ai-question="What have I written about recently?"',
        ):
            with self.subTest(control=control):
                self.assertIn(control, response.data)
        response.close()


if __name__ == "__main__":
    unittest.main()
