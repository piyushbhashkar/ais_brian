# Campaign lifecycle

Every campaign (a `CampaignBrief`) has one `status`. The app starts on **Start here** (`#/`), where a campaign is
created in one of three ways: import the offer catalog workbook (default), describe one offer in free text, or draft
from a ranked NBO offer. The code lives in `app/campaign_core/models.py` (`CampaignStatus`, `STATUS_LABELS`,
`LIFECYCLE_TRANSITIONS`, `can_transition`).

## States

| Status | Label | Meaning |
|---|---|---|
| `imported` | Imported | Created from one catalog row (offer x segment). Every required fact is present, but nobody has confirmed them. |
| `needs_facts` | Needs facts | A fact the copy needs is missing or wrong: price, USSD code (SMS and MMS), or an end date that is blank, past, or before launch. Free-text and NBO drafts also start here. |
| `ready` | Ready to compose | A person locked the facts on the Facts step. Compose may run. |
| `in_review` | In review | A comm plan exists. Checks are shown and wait for approval. |
| `approved` | Approved | Every check passes, or a reviewer approved with an override reason. |
| `exported` | Exported | The launch pack (xlsx, zip, or Unity Catalog save) was downloaded or saved. |

## Transitions

| From | To | Who or what moves it |
|---|---|---|
| (new) | `imported` | `POST /api/offers/to-briefs`, for a catalog row with every required fact |
| (new) | `needs_facts` | `POST /api/offers/to-briefs` for a row missing a fact; `POST /api/briefs/draft-from-text`; `POST /api/nbo/draft-brief` |
| (new) | `ready` | `POST /api/offers/to-briefs` with `lock_facts: true` (the importer ticks "catalog facts are confirmed") for a complete row |
| `imported` | `ready` | A person presses "Lock facts and compose" on the Facts step |
| `imported` | `needs_facts` | A re-import of the same row finds a missing fact |
| `needs_facts` | `ready` | A person fills the missing facts and locks them on the Facts step |
| `ready` | `needs_facts` | A person clears a required fact, or the end date passes |
| `ready` | `in_review` | A compose run (UI or batch job `jobs/generate_campaigns.py`) saves a plan |
| `in_review` | `approved` | A reviewer approves: zero errors, or an override reason (`POST /api/campaigns/{brief_id}/status`) |
| `in_review` | `ready` | A person edits the facts and must compose again |
| `in_review` | `needs_facts` | A fact the plan used becomes invalid (end date passes) |
| `approved` | `exported` | The launch pack is downloaded or saved to Unity Catalog |
| `approved` | `in_review` | Someone edits approved copy or re-runs the plan |
| `exported` | `in_review` | Someone edits exported copy or re-runs the plan |

`POST /api/campaigns/{brief_id}/status` (routes_workflow.py) rejects any move not in `LIFECYCLE_TRANSITIONS`.

Re-importing a catalog row updates its brief only while the brief is `imported` or `needs_facts`. From `ready` on, a
person has locked the facts, and the catalog no longer overwrites them. Brief ids are stable per offer x segment
(`cat-<offer>-<segment>-<hash>`), so a re-import never duplicates a campaign.

## Briefs saved before v2

Stored briefs written with the v1 values are read as:

| Stored | Read as |
|---|---|
| `draft` | `needs_facts` |
| `ready` | `ready` |
| `generated` | `in_review` |

The mapping runs in the `CampaignBrief.status` validator, so every read path (Delta, local JSON, request bodies)
sees v2 values. The `status` column of `campaign_briefs` keeps whatever was last written until the brief is saved
again.
