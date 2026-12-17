# Cosmos Control Center — experience increment

Date: 2026-09-08. Parent: approved enterprise visibility review T5.1–T5.3, refining PV-C3/F2.1. Change class A. This records the implemented presentation direction, not a release certification or a new authority surface.

## Surface decision

Ship the read-only web view first, using the existing Python Control Center server and extracted dependency-free HTML/CSS/JavaScript. A desktop wrapper remains the recorded destination after browser parity; no new desktop framework, IDE or chat client is introduced here. Cosmos 1.5 Observatory and existing Studio work are untouched.

The shared shell is the product: persistent World identity, activity time scope, explicit source coverage and provenance. The Observatory is a first-class view inside that shell, not a separate graph application.

## Navigation and questions

| View | Customer question | Source and interaction |
|---|---|---|
| Overview | What can Cosmos show me about this World? | Actual graph constellation preview, four qualified observations, latest narratives, source coverage |
| Activity | What happened, who acted, and what was the outcome? | Filtered chronological event history; exact event identity opens evidence drawer |
| Observatory | What exists, and how is it connected? | Actual graph nodes/edges in an illustrative 2D constellation; search, type filtering and paginated list alternative |
| Knowledge | What durable assertions exist and what is their lifecycle? | Knowledge-class source records; never substitutes artifacts for verified knowledge |
| Evidence | What supports this observation? | Filtered source records, actor/task/session metadata, disclosed JSON and related-record navigation |

Graph navigation and event filters survive reload through URL query parameters and hash routes. The World is selected by the server's configured source, not by a cosmetic selector. Graph counts are explicitly current snapshot inventory, independent of activity time scope. All five navigation items perform implemented actions; there are no decorative administration, execute, share or billing buttons.

## Visual direction

Deep ink background, matte layered panels, restrained violet identity, fine cool borders, clear system typography and generous spacing. Green denotes observed ready/success states; amber denotes partial coverage, demo or uncertainty; red denotes recorded denial/error rather than a claim of malicious intent. A luminous celestial constellation makes the durable World tangible. Actual records determine points and relationships; orbital guides and layout are illustrative. No 3D rendering, importance score, protected-loss estimate or artificial live progress is claimed.

Tokens reside in `tools/control_center/styles.css`. Local system font stack avoids remote font/network dependencies. UI/UX Pro Max informed source freshness, accessible status, focus, reduced motion and responsive behavior; marketing landing-page recommendations were not adopted for the operational application.

## State and disclosure contract

- `ready`, `empty`, `missing`, `error` and `not_connected` remain distinct source states.
- Demo mode carries a persistent prominent label; seed events do not become operational evidence.
- A missing effect source displays unavailable values, not successful zeroes.
- Completed effects are not claimed as verified tasks. Rejected approach records are not claimed as delivered learning. Dispatch counts are not model quality or project contribution.
- The server authorizes/serializes disclosure before delivery. Client rendering uses `textContent` and DOM/SVG construction; no source data becomes HTML, an executable URL, or authority.
- The evidence drawer shows disclosed records and exact event ID, distinct from effect lifecycle ID. Streaming is described as observation freshness, never authenticity proof.
- Read-only local scope is explicit. No UI action mutates the World or dispatches a model.

## Boundedness and accessibility

Activity pages contain 30 events; overview shows six. Graph fetches use explicit pagination with a 25,000-record bound and visible incomplete-coverage warning. Constellation renders at most 1,200 nodes, explicitly disclosed; all loaded record classes remain searchable in the paginated record list. Connected source totals are preserved. Graph positions are deterministic per record set.

Native navigation, labeled controls, native dialog/Escape/focus return, keyboard-operable hub points, record-list alternative, skip link and reduced-motion support are provided. The graph does not animate continuously. Live refresh is debounced, paused while the document is hidden and while interacting with filters or an open record drawer. Manual refresh remains available.

## Acceptance and remaining gates

Implementation is not completion of all T5 gates. Integrator must verify actual server routes, source-policy enforcement, empty/demo/error states, URL scope persistence, exact detail records, responsive screenshots and keyboard navigation. The three live supported golden workflows and novice comprehension study remain separate end-to-end acceptance work. Operational enterprise certification and native desktop packaging are not implied by this shell.

Rollback unit: extracted assets plus server presentation route switch; original source records and 1.5 surface remain unaffected.
