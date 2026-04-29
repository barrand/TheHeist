#!/usr/bin/env bash
# Map a memorable hostname to the production Cloud Run frontend.
#
# Prerequisite: own a domain (e.g. playheist.example.com) and access to its DNS.
#
# Usage:
#   export GCP_PROJECT=gen-lang-client-0728820454
#   export REGION=us-west1
#   export SERVICE=heist-frontend
#   export DOMAIN=play.yourdomain.com
#   ./backend/scripts/map_cloud_run_custom_domain.sh
#
# Then add the DNS records gcloud prints (usually A/AAAA + optional TXT).
# Google-managed SSL is provisioned automatically after DNS propagates.
#
set -euo pipefail

: "${GCP_PROJECT:?Set GCP_PROJECT}"
: "${REGION:?Set REGION}"
: "${SERVICE:?Set SERVICE}"
: "${DOMAIN:?Set DOMAIN}"

gcloud config set project "${GCP_PROJECT}"

echo "Creating domain mapping for ${DOMAIN} -> ${SERVICE} (${REGION})..."
gcloud beta run domain-mappings create \
  --service="${SERVICE}" \
  --domain="${DOMAIN}" \
  --region="${REGION}" \
  --project="${GCP_PROJECT}"

echo
echo "Run this to see required DNS records:"
echo "  gcloud beta run domain-mappings describe --domain=${DOMAIN} --region=${REGION} --project=${GCP_PROJECT}"
