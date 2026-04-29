#!/usr/bin/env bash
# Build Flutter web with production API/WebSocket URL and deploy to Firebase Hosting.
# Live site: https://theheist-game.web.app (and .firebaseapp.com)
#
# Prereqs: firebase CLI logged in (`firebase login`), project in ../.firebaserc
#
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

BACKEND_URL="${BACKEND_URL:-https://heist-backend-163385337021.us-west1.run.app}"
export BACKEND_URL

echo "Building Flutter web (BACKEND_URL=$BACKEND_URL)..."
cd frontend
flutter pub get
flutter build web --release --dart-define=BACKEND_URL="$BACKEND_URL"

cd "$ROOT"
PROJECT="$(python3 -c "import json; print(json.load(open('$ROOT/.firebaserc'))['projects']['default'])")"
echo "Deploying Hosting to Firebase project: $PROJECT..."
firebase deploy --only hosting --non-interactive

echo
echo "Done. Open: https://${PROJECT}.web.app"
