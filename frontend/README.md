# the_heist

A new Flutter project.

## Production URL

Deployments use **Google Cloud Run**. The default hostname is long and includes your project number — that cannot be shortened on Google’s side.

| | URL |
|---|-----|
| **Game (frontend)** | `https://heist-frontend-163385337021.us-west1.run.app` |
| **API / WebSocket** | `https://heist-backend-163385337021.us-west1.run.app` |

Pushes to `main` trigger Cloud Build (`cloudbuild.yaml`) and redeploy both services.

### A shorter, memorable link

Use a **custom domain** you control (e.g. `play.yourdomain.com` or `theheist.example.com`):

1. In [Cloud Run → your frontend service → Custom domains](https://console.cloud.google.com/run), map the hostname to `heist-frontend` in `us-west1`, **or** run:

   ```bash
   export GCP_PROJECT=gen-lang-client-0728820454
   export REGION=us-west1
   export SERVICE=heist-frontend
   export DOMAIN=play.yourdomain.com
   chmod +x backend/scripts/map_cloud_run_custom_domain.sh
   ./backend/scripts/map_cloud_run_custom_domain.sh
   ```

2. Add the **DNS records** the command prints (A/AAAA, sometimes TXT) at your registrar.

3. Wait for SSL provisioning (often 15–60 minutes after DNS propagates).

Share the custom URL with players; no app code changes are required.

## Getting Started

This project is a starting point for a Flutter application.

A few resources to get you started if this is your first Flutter project:

- [Lab: Write your first Flutter app](https://docs.flutter.dev/get-started/codelab)
- [Cookbook: Useful Flutter samples](https://docs.flutter.dev/cookbook)

For help getting started with Flutter development, view the
[online documentation](https://docs.flutter.dev/), which offers tutorials,
samples, guidance on mobile development, and a full API reference.
