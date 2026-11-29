---
id: troubleshooting-api
title: Troubleshooting the Lumora API
doc_type: troubleshooting
tiers: [pro, enterprise]
effective_date: 2026-05-01
version: "1.3"
---

# Troubleshooting the Lumora API

API access is available on Pro and Enterprise plans only.

## Rate Limits

Pro workspaces can make **600 requests per minute**; Enterprise workspaces **6,000 requests per minute**. Limits apply per workspace, not per API key. When the limit is exceeded the API responds with HTTP `429 Too Many Requests` and a `Retry-After` header in seconds.

Recommended handling:
1. Respect the `Retry-After` header before retrying.
2. Use exponential backoff with jitter for repeated 429s.
3. Batch file metadata calls using the `/v2/files:batchGet` endpoint (up to 100 IDs per call).
4. Use webhooks instead of polling for change notifications.

Rate limits cannot be raised on Pro. Enterprise customers can request a temporary increase through their account manager.

## Authentication Errors

- `401 invalid_token`: the API key was revoked or mistyped. Create a new key in Admin Console > Developers > API keys.
- `403 insufficient_scope`: the key lacks a required scope (for example `files:write`). Keys must be recreated to change scopes.

## Webhooks Not Arriving

1. Confirm the endpoint returns HTTP 2xx within 10 seconds — slower responses are treated as failures.
2. Webhooks are retried 8 times over 24 hours with exponential backoff, then disabled. Re-enable them in Admin Console > Developers > Webhooks.
3. Verify the `Lumora-Signature` header using the signing secret, and allow traffic from Lumora's published IP ranges.
