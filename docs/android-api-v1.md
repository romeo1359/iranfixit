# Android client API (v1)

Base URL: `https://api.iranfixit.ir/api/v1/`

This document describes the API infrastructure for the future Kotlin client.
The existing web client continues to use Django sessions and CSRF. Native
clients use opaque bearer tokens; do not put credentials in query parameters or
write access/refresh tokens to logs.

## Sign in

### Phone OTP login

1. `GET /auth/captcha/` and display the returned `question`.
2. `POST /auth/otp/send/` with `phone`, `purpose: "mobile_login"`,
   `captcha_token`, and `captcha_answer`. The response is intentionally generic
   so it does not reveal whether a phone is registered.
3. `POST /auth/otp/verify/` with `phone`, `purpose: "mobile_login"`, the
   returned challenge `token`, the SMS `code`, a random per-install `device_id`,
   and a human-readable `device_name`. Successful verification returns the
   same short-lived access/rotating refresh token pair as password sign-in.

OTP is single-use, expires quickly, has server-side attempt and sending limits,
and does not require Android SMS-reading permission. Never log OTPs or tokens.

`POST /auth/token/` (`application/json`):

```json
{
  "identifier": "09120000000",
  "password": "user password",
  "device_id": "random-install-uuid",
  "device_name": "Android phone"
}
```

Use a random ID generated once per app installation. Do not use IMEI, Android
ID, phone number, or another hardware identifier as `device_id`.

The response contains a 15-minute `access_token`, a rotating refresh token,
`session_id`, account profile, and the list of organizations the account owns
or has an active membership in. Keep tokens in Android Keystore-backed storage.

Send access tokens as:

```http
Authorization: Bearer <access_token>
```

For organization-scoped operations, also send `X-Organization-ID`. The server
accepts the organization only if it is active and the signed-in user owns it or
has an active membership in it. Endpoint-specific role and capability checks
still apply; knowing an organization ID is not authorization.

## Refresh and sign out

- `POST /auth/token/refresh/` with `{"refresh_token":"..."}` rotates both
  credentials. A refresh token must be treated as single-use.
- `POST /auth/sessions/current/revoke/` revokes the current bearer session.
- `GET /auth/sessions/` lists the account's active app sessions.
- `DELETE /auth/sessions/{session_id}/` revokes one of that account's sessions.

If the access token expires, refresh once and retry the original request once.
If refresh returns `401`, clear credentials and require sign-in. If a previously
rotated refresh token is reused, the server revokes that device session.

## Response and errors

Responses use the `ok`, `api_version`, and `data`/`error` envelope. Money values
are strings in Toman; dates are ISO-8601. Lists are bounded and paginated with
`page` and `page_size` where documented. Treat `401` as sign-in/refresh,
`403` as a permission/workspace issue, `409` as a state conflict, `422` as
validation feedback, and `429` as a retry-after/rate-limit response.

## API currently exposed

- Authentication, account/workspace identity, and session management.
- Public theft-report configuration, submission, and owner-protected tracking.
- Public auction catalogue and authenticated bid submission.
- Supplier profile, part requests, and offers.
- Workshop inventory alerts and online-repair opportunities/offers.
- Unified notifications.
- Read-only workshop financial report: `GET /finance/report/?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD`.
  The range is capped at 366 days; amounts are Toman strings, with a preceding-period comparison.
- Read-only debtor/creditor subledger: `GET /people/debtors/?status=debtor&page=1&page_size=25&q=`.
  The selected organization must be an active workshop the signed-in account owns
  or actively belongs to, and the account must have finance or reports capability.
  Page size is capped at 100.

The API has not yet exposed every web-panel screen. Repair reception/workflow,
repair history, full customer/person files, financial statements/payments, and
remaining inventory actions are not included in this first Android release.
Add and test each API contract before exposing a corresponding app screen; do
not call HTML routes. Every future write endpoint must enforce role,
organization, object ownership, idempotency where relevant, and audit/financial
rules on the server.

## Android implementation notes

- Kotlin + Retrofit/OkHttp; one interceptor adds the current bearer token.
- An OkHttp `Authenticator` refreshes tokens on `401`, guarded by a mutex to
  avoid parallel refresh races; retry a request no more than once.
- Repository/UseCase/ViewModel layers keep UI separate from API contracts.
- Jetpack Compose is a client choice and does not change server authorization.
- Push notifications may use FCM, but notification payloads should contain
  minimal data and open an authenticated API detail route.
- The app must not connect to PostgreSQL or use MCP as its business API.
