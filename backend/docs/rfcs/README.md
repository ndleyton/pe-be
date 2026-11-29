# Design docs (RFCs)

Larger changes start as a written proposal with alternatives and tradeoffs. If you are new here, start with [0011: zero-downtime deploys](0011-zero-downtime-backend-deploys.md), [0001: provider-normalized tool calling](0001-chat-llm-adapter.md) or [0014: shared exercise catalog](0014-shared-exercise-catalog.md).

| RFC | Title | Status |
| --- | --- | --- |
| [0001](0001-chat-llm-adapter.md) | Provider-Normalized Chat Tool Calling | Done |
| [0002](0002-chat-image-support.md) | Chat Image Input Support for Gemini | Done |
| [0003](0003-single-vps-hetzner-deployment.md) | Single-VPS Deployment with Hosted Frontend | Done |
| [0004](0004-backend-cron-jobs-on-vps.md) | Backend Cron Jobs on a VPS | Done |
| [0005](0005-caching-high-traffic-get-requests-on-vps.md) | Caching High-Traffic GET Requests on the VPS | Done |
| [0006](0006-public-user-profiles-and-workout-reuse.md) | Public User Profiles and Workout-to-Routine Reuse | Implemented (core profile, activity and reuse flows) |
| [0007](0007-exercise-type-candidate-image-uploads.md) | Exercise Type Candidate Image Uploads | Implemented (core upload and review flow) |
| [0008](0008-workout-photo-attachments.md) | Workout Photo Attachments | Implemented |
| [0009](0009-model-upgrades.md) | PersonalBestie Model Selection and Quota Optimization (Revised) | Not recorded |
| [0010](0010-set-sides-ordering-and-exercise-variations.md) | Set Sides, Ordering, and Exercise Variations | Partially implemented (set sides, ordering and left/right creation) |
| [0011](0011-zero-downtime-backend-deploys.md) | Zero-Downtime Backend Deploys | Accepted (option A implemented) |
| [0012](0012-media-on-r2.md) | Serve Media from Cloudflare R2 | In progress (phase 1 implemented) |
| [0014](0014-shared-exercise-catalog.md) | A shared exercise catalog for guests and signed-in users | Partially implemented |
| [0016](0016-routine-programs-and-ordered-routine-collections.md) | Routine Programs and Ordered Routine Collections | Implemented (core) |

Numbers are never reused. Check open pull requests before picking the next one.
