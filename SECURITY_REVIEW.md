# Security review

Reviewed 2026-11-29. This is a code and regression-test review of the application,
not a penetration-test certification of its host or authentication proxy.

## Deployment boundary

Keep the application bound to loopback behind an authenticated private proxy.
It intentionally has no separate login or per-user roles. Every authorized
visitor can see imported sales and use the configured import controls. Host and
Origin checks are browser protections, not authentication.

## Changes from this review

- Bound concurrent HTTP workers to 32. Excess connections receive a retryable
  503 rather than creating unbounded threads.
- Reject cross-site API reads before geocoding, as well as cross-site writes.
  Reject duplicate or malformed authority/origin headers, ambiguous query
  parameters, and malformed, excessively nested or non-finite JSON.
- Add a Content Security Policy and same-origin resource policy. Scripts,
  workers and fonts load locally; map images are limited to the tile provider.
  Inline styles remain necessary for Leaflet layout. Inline scripts are blocked.
- Preflight refresh authorization before creating a worker. Disabled, expired,
  exhausted or damaged allowances cannot become new provider purchases. Safe
  cached publication and reconciliation retain the original grant and run IDs.
- Preserve private raw acquisition evidence alongside normalized records so
  sale-history and property-type review does not require another download.
- Refuse provider HTTP redirects before forwarding API credentials. Failed or
  uncertain requests retain their reservations and are not automatically retried.

## Inspected protections

Static files remain confined to the public directory. Provider keys remain in
owner-only server configuration and are redacted from public status. Logs omit
searched addresses. Provider requests have durable call/byte/spending limits;
an uncertain purchase is not automatically repeated. Imported records remain
subject to sold-date, price, property-type and provenance checks.

Popup, tooltip and result rendering was inspected for untrusted HTML. Labels
are escaped, prices are numerically formatted, and sale links use an allowlist.
This matters for Leaflet's HTML-taking APIs: its maintainers explain that
applications must sanitize their inputs in their
[CVE-2025-69993 statement](https://github.com/Leaflet/Leaflet/issues/10214).
The review retained the existing stable Leaflet version and added CSP as a
second layer of protection.

Regression coverage exercises cross-origin rejection before dispatch, malformed
requests, saturation and recovery, static path containment, private status,
authorization limits, cached publication and interrupted requests. The public
source audit checks for private runtime files, credentials, personal paths and
deployment identifiers before release.

## Remaining limits

Use a maintained Python runtime for hosting; legacy compatibility tests do not
provide security support for an end-of-life interpreter. See the
[Python release status](https://devguide.python.org/versions/).

The service and provider quotas are shared by trusted visitors. The connection
cap does not prevent every denial-of-service pattern. Operating-system updates,
proxy access policies and provider-account security require separate host and
account checks. A native Chrome walkthrough verified desktop controls and a
400px responsive drawer. Physical-device and screen-reader testing remain
outstanding.
