# Interaction review

Status: source and interaction regression review refreshed on 2026-11-29. The current pass preserves the existing palette and typography. A native Chrome walkthrough subsequently verified the desktop layout and a 400px responsive viewport. Physical-device and screen-reader verification remain outstanding.

## Current review

| Priority | Finding | Change |
| --- | --- | --- |
| Medium | Address, estimate, and status reads could wait indefinitely after a connection interruption. | Read-only API calls abort after 30 seconds with an actionable error. Refresh acknowledgements have a separate 60-second deadline and reconcile using GET status afterward. Caller cancellation still prevents stale search and estimate responses. POST requests are never retried automatically. |
| Medium | An interrupted refresh response could re-enable the button even though the server might already be importing. | The control stays disabled during submission and read-only status reconciliation. Old status reads cannot acknowledge a newer submission. Tests verify exactly one POST, followed by GET, and block duplicate refreshes or CSV imports while submission is pending or uncertain. |
| Medium | A configured provider could appear ready even with an exhausted free allowance or another server-side restriction. | The button and persistent explanation use the server's refresh readiness. Cached publication is labeled separately; replacing a key requires saving before refresh. |
| Medium | Old snapshots were described as “recent sold homes,” and a failed reload obscured the fact that the previous map was still available. | The header says “saved sold homes.” The map shows the snapshot date and the panel shows its age. Failed reads preserve the cached map and offer a read-only retry. |
| Medium | Failed estimates had no direct recovery action. | A retry button reruns the estimate using the current location and assumptions. Busy state is exposed to assistive technology and cleared on completion or cancellation. |
| Low | Small map/header controls and the search submit button were harder to tap than the drawer handle. | Primary controls have a 44px minimum target. Search results and map notices move with the slightly taller controls; the narrow header gets a compact layout. |
| Low | Search results were not announced, and multiple or approximate geocoding matches did not explain the required next action. | Suggestion counts and explicit-choice guidance appear in the existing live status. Approximate street locations still require a deliberate selection. Desktop address selection retains keyboard focus; coarse-pointer selection dismisses the mobile keyboard. The address field has a distinct keyboard focus outline. |

The current pass runs **54 tests** across frontend interactions, resilience, provider controls, map resizing, and surface movement. It adds fifteen regression tests covering request deadlines/cancellation, cached-map failure, snapshot date wording, estimate retry, readiness gating, unsaved keys, interrupted refresh reconciliation, stale status reads during submission, address-selection focus, and historical allowance wording. `node --check public/app.js` also passes. These are deterministic event/helper tests, not rendered browser or screen-reader tests.

No extra service, provider request, paid refresh, or subscription is needed for these changes. The periodic snapshot reload reads the local server only. New sale acquisition still requires an explicit authorized refresh.

### Current rendered verification

The dedicated browser connection was unavailable for this chat, but native
macOS accessibility control of Chrome worked. The walkthrough confirmed:

- The map and shoreline mask rendered with the published sale count.
- A partial address produced a local suggestion; Down and Enter selected it,
  showed an estimate and retained desktop keyboard focus.
- Changing bedrooms recomputed the estimate; dragging moved the map with its
  shading aligned at the end of the gesture.
- The data dialog opened, showed refresh disabled, and Escape restored focus
  to its opening button.
- At a 400px responsive width, a downward handle drag collapsed the drawer
  from about 298px to 64px; tapping restored the prior height.

The only console error observed was a missing site icon. A relative SVG icon
was added so subpath deployments do not request the host's root favicon.
The budget wording also now distinguishes a closed import's historical
reservations from a current bill or permission to spend again.
These observations do not verify physical iPhone pinch behavior, mobile
keyboard resizing, screen readers, or every frame during a drag.

## Earlier findings and evidence

| Original priority | Finding | Resolution and evidence |
| --- | --- | --- |
| High | The initial drawer could not move below its existing 43% lower bound. | Added three snap positions, including a 64px minimized state. Browser touch verification reported a 95px downward drag moving the 301px drawer to 206px under the finger, then settling at 64px. Regression tests pass. |
| Medium | After scrolling to an estimate, only a small, unlabeled handle remained available for collapse. | A persistent 44px handle now labels its action, supports tap/keyboard controls, and restores the previous open state. Minimized content is inert. Native result scrolling is retained. |
| Medium | Mobile searches placed the selected marker behind the expanded drawer; region fitting assumed a fixed drawer height. | Marker positioning uses the target drawer height, and region fitting measures its current height. Browser verification reported the marker at y=133–161 above the drawer's y=235 upper edge. |
| Medium | The initial state's 520px maximum height conflicted with larger drag heights. | Shared drawer geometry now controls all snap states and overlays; conflicting mobile minimum/maximum limits were removed. Code review and snap-position tests pass. |
| Medium | Reduced motion did not cover JavaScript map inertia and keyboard panning. A follow-up review also found runtime pinch/fade paths. | The map overrides ordinary pan/view calls, disables inertia and pinch-release animation when reduced motion is active, and disables cached JavaScript tile fading. Runtime preference changes update inertia and pinch options. Overrides were checked against vendored Leaflet 1.9.4. Browser verification reported zero-second CSS transitions. |
| Medium | Cancelled searches retained a permanent “Finding that address…” status. | Cancellation clears status, aborts the request, and ignores late responses. The new cancellation regression test passes. |
| Medium | A delayed estimate could override manual content scrolling. | Pointer, wheel, and keyboard interactions suppress delayed automatic scrolling. Tests confirm native content events are not prevented. Browser verification reported content scroll changing from 181px to 883px while the drawer stayed 525px high. |
| Medium | A delayed geocode response could reopen a drawer minimized while lookup was pending. | Manual minimization cancels address lookup. The new integration-style helper test confirms a late response cannot select a location or reopen the 64px drawer. |
| Low | A rejected horizontal drag could produce a click and accidentally collapse the drawer. | Movement beyond tap tolerance suppresses the following click even when no vertical drag begins. The new horizontal-movement, release, and click regression test passes. |

## Existing strengths

- Search suggestions support arrow keys and Enter, Escape cancellation, escaped labels, and protection against stale responses.
- Estimate requests abort obsolete work and hide stale marker prices immediately.
- Native dialogs have accessible names, close controls, Escape behavior, and backdrop dismissal.
- Map resizing observes real element dimensions, and the shading remains geographically attached during movement.

## Earlier verification and limitations

The independent reviewer reran all 28 tests across `test_frontend_interactions.js` (18), `test_map_resize.js` (7), and `test_surface_motion.js` (3); all passed. Final code review confirmed the fixes for delayed geocoding, runtime motion preferences, and horizontal gesture clicks. These tests exercise extracted helpers and do not themselves simulate browser layout or native gesture arbitration.

The browser evidence in the table was supplied by the root agent using actual browser touch-event dispatch. The root agent also verified that Escape closes the dialog and returns focus. Physical iOS/Android touch behavior, mobile keyboard variations, and screen-reader navigation remain unverified. A map loaded with reduced motion keeps zoom animation disabled if the preference is later turned off; this avoids changing Leaflet's initialization-dependent animation capability. No private data, provider configuration, payment settings, or external actions were inspected or changed for this review.
