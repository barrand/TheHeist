# the_heist

A new Flutter project.

## Production URL

| | URL |
|---|-----|
| **Game (Firebase Hosting — short, easy to share)** | [https://theheist-game.web.app](https://theheist-game.web.app) |
| **Game (Cloud Run — same build pipeline as backend)** | `https://heist-frontend-163385337021.us-west1.run.app` |
| **API / WebSocket** | `https://heist-backend-163385337021.us-west1.run.app` |

The Flutter web client is built with `--dart-define=BACKEND_URL=…` pointing at the Cloud Run backend, so **Firebase Hosting only serves static files**; multiplayer still uses your existing backend.

### Deploy updates to the short URL

From the repo root (after `firebase login`):

```bash
chmod +x backend/scripts/deploy_firebase_hosting.sh
./backend/scripts/deploy_firebase_hosting.sh
```

Config: `firebase.json` + `.firebaserc` (default Firebase project `theheist-game`).

Pushes to `main` still trigger **Cloud Build** (`cloudbuild.yaml`) for the Docker/Cloud Run images; run the script above when you want the **`.web.app`** site to match a new frontend build.

### Custom domain on Cloud Run (optional)

The default **Cloud Run** hostname cannot be shortened without your own domain. To map e.g. `play.yourdomain.com` to `heist-frontend`, see `backend/scripts/map_cloud_run_custom_domain.sh` and the [Cloud Run custom domains](https://cloud.google.com/run/docs/mapping-custom-domains) docs.

## Getting Started

This project is a starting point for a Flutter application.

A few resources to get you started if this is your first Flutter project:

- [Lab: Write your first Flutter app](https://docs.flutter.dev/get-started/codelab)
- [Cookbook: Useful Flutter samples](https://docs.flutter.dev/cookbook)

For help getting started with Flutter development, view the
[online documentation](https://docs.flutter.dev/), which offers tutorials,
samples, guidance on mobile development, and a full API reference.
