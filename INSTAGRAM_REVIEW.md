# Instagram Login review • disconnected

No route registration, network client, scheduler, secrets, migrations or Threads imports.
Only an injected offline test double is supported. Never set offline=True on a real transport.
Run from repository root with python -m unittest discover -s tests -p test_instagram_review.py -v.

## Before enabling anything

1. In Meta's existing App Dashboard confirm Instagram API with Instagram Login, app roles,
   access level and Instagram app ID. No Facebook Page flow. The proposed exact return URLs
   below are NOT registered or deployed. Each must match dashboard, authorize and code exchange exactly.

   - https://stella-messagehelp-mcp.onrender.com/oauth/instagram/en/callback
   - https://stella-messagehelp-mcp.onrender.com/oauth/instagram/ru/callback

2. Bind each channel to the verified Instagram-scoped user_id and username independently.
   Verify /me fields with an authorized sandbox first. Never auto-adopt an ID from an incoming code.
   Begin from an authenticated owner POST with CSRF protection. Supply a high-entropy server-side
   owner session nonce (Secure, HttpOnly, SameSite=Lax cookie). Register the GET callback only
   after disabling query logging at proxy, app, telemetry and client. Keep all secrets outside Git.
   Request only instagram_business_basic,instagram_business_content_publish.
3. Mock transport arguments describe form POST or GET parameters; bearer denotes an Authorization
   header. No redirects, no HTTP retries for writes, sanitize errors. Verify API version before use.
   Pin and test cryptography.Fernet with a dedicated externally managed key per channel.
   Tests use an opaque fake vault. SQLite models atomic transitions only. Use a separate durable
   store with the same transactions before deployment. Do not use ephemeral Render local storage.
4. Validate immutable public JPEG bytes and approved hosting upstream. Reserve one canonical local
   date per channel. Retrying a status GET is safe with backoff and provider quota checks.
   Hold stuck creating/publishing or review jobs for reconciliation against provider history.
   Do not recreate on timeout. Verify returned media ownership and permalink before reporting success.
   A published mock receipt is not a live publication. No activation until owner consent and staging.

Meta documentation:
- https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login
- https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/content-publishing
