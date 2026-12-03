# Verify Google sign-in and Groq in isolation

Use a disposable Firebase project, a dedicated Groq project, a fresh browser profile, and a Google test account you control. Use synthetic schedules throughout. Create or edit cloud resources only after the project owner approves the test.

1. In the disposable Firebase project, register a Web app. Enable Google under Authentication → Sign-in method and add `localhost` under Authentication → Settings → Authorized domains. Add your Google test account to the OAuth audience if the project uses Testing mode. Keep the Firebase-generated `PROJECT_ID.firebaseapp.com` domain. [Google provider setup](https://firebase.google.com/docs/auth/web/google-signin)
2. Optionally enable Email/Password to verify the separate account flow. The app does not use a Firebase database, so leave Firestore and Realtime Database unused. Check that the generated Firebase web API key is restricted to the Firebase services it needs. [Firebase API key guidance](https://firebase.google.com/docs/projects/api-keys)
3. Create and select a test project in the Groq Console. Create a test-only API key, set a small project rate limit if available, and choose a model with JSON Object Mode. [Groq projects](https://console.groq.com/docs/projects) · [JSON output guidance](https://console.groq.com/docs/structured-outputs)
4. In the disposable project's Authentication → Users, copy the test account's **UID**. If the Google account has never signed into this project, start the app with the switch off, sign in once, then copy its UID from the console. Copy `.env.example` to `.env`. Set the generated web configuration and test provider settings. Leave the allowed origin and Auth emulator settings blank for the localhost smoke test.

```dotenv
FIREBASE_WEB_CONFIG={"apiKey":"<firebase-web-key>","authDomain":"<project-id>.firebaseapp.com","projectId":"<project-id>","appId":"<web-app-id>"}
GROQ_API_KEY=<groq-test-key>
GROQ_MODEL=openai/gpt-oss-20b
APP_ALLOWED_ORIGIN=
AI_ENABLED=true
AI_ALLOWED_UIDS=["<disposable-firebase-user-uid>"]
FIREBASE_AUTH_EMULATOR_HOST=
```

From the activated environment used in the README, start the server.

```sh
unset GROQ_API_KEY GROQ_MODEL FIREBASE_WEB_CONFIG FIREBASE_AUTH_EMULATOR_HOST APP_ALLOWED_ORIGIN AI_ENABLED AI_ALLOWED_UIDS
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env --no-proxy-headers --no-access-log
```

5. Open [http://localhost:8000](http://localhost:8000) in the separate profile. Verify `/api/config` identifies the disposable project and contains no Groq key. Allow the Google popup and sign in. Confirm the test account in the disposable project's Authentication → Users.
6. Load the synthetic example, enable AI, and build a schedule. Inspect the response to `POST /api/schedules`. A successful provider proposal returns `source: ai`, and any fallback returns `source: fallback` with a warning. Check that the browser contacts the app's API only for scheduling and that Groq usage appears in the test project. Keep bearer tokens out of screenshots and logs.
7. With the test user still invited, blank the Groq key and restart to exercise the validated fallback. Set `AI_ENABLED=false`, restart, and confirm the AI option disappears while local planning still works. Save a schedule, reload, sign out, and verify that the signed-in schedule does not appear in guest mode. Stop the loopback server and clear the browser test profile when finished. Remove and revoke the test key in the Groq test project with the owner's approval.

Automated browser tests use the loopback Firebase Auth emulator and have Groq disabled. The offline provider tests use scripted responses and never contact Groq.
