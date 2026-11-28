# Deloitte sample creative QA

Run on 20 Nov 2026 over the 32 Deloitte sample creatives in `Campaign Assets/{Prepaid,Postpaid}/Images/{MMS,PNS}/` (the `v1/` folders were skipped). Each image went through `campaign_core.creative_qa.qa_creative`. The vision model `databricks-gemini-3-8-flash` transcribed the on-image text, then `validator.validate_extracted_creative_text` checked it against the brief. Language comes from the `_TH` / `_EN` file suffix.

Briefs used, from `data/sample_briefs.json`:

- Prepaid creatives were checked against `prepaid-seg1-220` (Segment 1, THB 150 to 220 incl. VAT, ReelShort free 3 months then 39 THB/month, ends 17 Oct 2026).
- Postpaid `MaxSP_399` creatives were checked against `postpaid-seg3-399` (Segment 3, THB 299 to 399 excl. VAT, 20GB 5G then 1Mbps, 100 minutes, freebie 3GB for 30 days, ends 9 Oct 2026).

Every error below was checked by eye against the image. The 32 images took 36.9 s wall time at 4-way concurrency.

## Summary

The validator found 44 errors across 28 of the 32 images. The other 4 (prepaid MMS V5 TH/EN, MMS V7 EN, PNS V5 TH) have no errors but still carry warnings.

| Defect | Images | On image | Plan |
|---|---|---|---|
| Wrong end date | all 20 postpaid | 29 Sep 2026 / 29 ก.ย. 2569 | 9 Oct 2026 / 9 ต.ค. 2569 |
| Freebie validity | postpaid MMS V6, PNS V4, PNS V6 (TH and EN) | 3GB 3 days / 3 วัน | 3GB 30 days / 30 วัน |
| Data and voice | postpaid PNS V1 (TH and EN) | 25GB, 300 minutes | 20GB, 100 minutes |
| English spelling | postpaid MMS V2, MMS V3, PNS V2, PNS V3 (EN) | Hight-speed | High-speed |
| VAT phrase missing beside price | 7 prepaid images | 70 บ., 220 บ., THB 70 | 70 บ. (รวม VAT), 220 บ. (รวม VAT), THB 70 (incl. VAT) |

Every prepaid image carries three warnings. None shows the 17 Oct 2026 end date, and no image discloses the ReelShort charge of 39 THB/month from month 4 or that the customer can cancel later (rule R11). R7 lets the final-call stage drop the end date, so on the V7 "last call" creatives the missing date may be intended.

## Postpaid, Segment 3 brief

| File | Lang | Severity | Finding | On image | Plan |
|---|---|---|---|---|---|
| MMS_P230820119_5G_MaxSP_399_V2_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| MMS_P230820119_5G_MaxSP_399_V2_EN.jpg | EN | error | Spelling | Hight-speed | High-speed |
| MMS_P230820119_5G_MaxSP_399_V2_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| MMS_P230820119_5G_MaxSP_399_V3_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| MMS_P230820119_5G_MaxSP_399_V3_EN.jpg | EN | error | Spelling | hight-speed | high-speed |
| MMS_P230820119_5G_MaxSP_399_V3_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| MMS_P230820119_5G_MaxSP_399_V5_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| MMS_P230820119_5G_MaxSP_399_V5_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| MMS_P230820119_5G_MaxSP_399_V6_EN.jpg | EN | error | Freebie validity | 3GB 3 days | 3GB 30 days |
| MMS_P230820119_5G_MaxSP_399_V6_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| MMS_P230820119_5G_MaxSP_399_V6_TH.jpg | TH | error | Freebie validity | 3GB 3วัน | 3GB 30 วัน |
| MMS_P230820119_5G_MaxSP_399_V6_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| PNS_P230820119_5G_MaxSP_399_V1_EN.jpg | EN | error | 5G data allowance | 25GB | 20GB |
| PNS_P230820119_5G_MaxSP_399_V1_EN.jpg | EN | error | Voice minutes | 300 voice mins | 100 voice mins |
| PNS_P230820119_5G_MaxSP_399_V1_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| PNS_P230820119_5G_MaxSP_399_V1_TH.jpg | TH | error | 5G data allowance | 25GB | 20GB |
| PNS_P230820119_5G_MaxSP_399_V1_TH.jpg | TH | error | Voice minutes | 300 นาที | 100 นาที |
| PNS_P230820119_5G_MaxSP_399_V1_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| PNS_P230820119_5G_MaxSP_399_V2_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| PNS_P230820119_5G_MaxSP_399_V2_EN.jpg | EN | error | Spelling | Hight-speed | High-speed |
| PNS_P230820119_5G_MaxSP_399_V2_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| PNS_P230820119_5G_MaxSP_399_V3_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| PNS_P230820119_5G_MaxSP_399_V3_EN.jpg | EN | error | Spelling | hight-speed | high-speed |
| PNS_P230820119_5G_MaxSP_399_V3_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| PNS_P230820119_5G_MaxSP_399_V4_EN.jpg | EN | error | Freebie validity | 3GB 3 days | 3GB 30 days |
| PNS_P230820119_5G_MaxSP_399_V4_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| PNS_P230820119_5G_MaxSP_399_V4_TH.jpg | TH | error | Freebie validity | 3GB 3 วัน | 3GB 30 วัน |
| PNS_P230820119_5G_MaxSP_399_V4_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| PNS_P230820119_5G_MaxSP_399_V5_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| PNS_P230820119_5G_MaxSP_399_V5_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |
| PNS_P230820119_5G_MaxSP_399_V6_EN.jpg | EN | error | Freebie validity | 3GB 3 days | 3GB 30 days |
| PNS_P230820119_5G_MaxSP_399_V6_EN.jpg | EN | error | End date | 29 Sep 2026 | 9 Oct 2026 |
| PNS_P230820119_5G_MaxSP_399_V6_TH.jpg | TH | error | Freebie validity | 3GB 3 วัน | 3GB 30 วัน |
| PNS_P230820119_5G_MaxSP_399_V6_TH.jpg | TH | error | End date | 29 ก.ย. 2569 | 9 ต.ค. 2569 |

## Prepaid, Segment 1 brief

| File | Lang | Severity | Finding | On image | Plan |
|---|---|---|---|---|---|
| MMS_5G220B5GB15M50GB_V3_EN.jpg | EN | error | VAT phrase missing | THB 70 | THB 70 (incl. VAT) |
| MMS_5G220B5GB15M50GB_V3_EN.jpg | EN | warning | End date missing | (none) | 17 Oct 2026 |
| MMS_5G220B5GB15M50GB_V3_EN.jpg | EN | warning | ReelShort month-4 charge not disclosed | (none) | then THB 39/month from month 4 |
| MMS_5G220B5GB15M50GB_V3_EN.jpg | EN | warning | ReelShort cancel-later not disclosed | (none) | you can cancel later |
| MMS_5G220B5GB15M50GB_V3_TH.jpg | TH | error | VAT phrase missing | 70 บ. | 70 บ. (รวม VAT) |
| MMS_5G220B5GB15M50GB_V3_TH.jpg | TH | error | VAT phrase missing | 220 บ. | 220 บ. (รวม VAT) |
| MMS_5G220B5GB15M50GB_V3_TH.jpg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| MMS_5G220B5GB15M50GB_V3_TH.jpg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| MMS_5G220B5GB15M50GB_V3_TH.jpg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| MMS_5G220B5GB15M50GB_V5_EN.jpg | EN | warning | End date missing | (none) | 17 Oct 2026 |
| MMS_5G220B5GB15M50GB_V5_EN.jpg | EN | warning | ReelShort month-4 charge not disclosed | (none) | then THB 39/month from month 4 |
| MMS_5G220B5GB15M50GB_V5_EN.jpg | EN | warning | ReelShort cancel-later not disclosed | (none) | you can cancel later |
| MMS_5G220B5GB15M50GB_V5_TH.jpg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| MMS_5G220B5GB15M50GB_V5_TH.jpg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| MMS_5G220B5GB15M50GB_V5_TH.jpg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| MMS_5G220B5GB15M50GB_V7_EN.jpeg | EN | warning | End date missing | (none) | 17 Oct 2026 |
| MMS_5G220B5GB15M50GB_V7_EN.jpeg | EN | warning | ReelShort month-4 charge not disclosed | (none) | then THB 39/month from month 4 |
| MMS_5G220B5GB15M50GB_V7_EN.jpeg | EN | warning | ReelShort cancel-later not disclosed | (none) | you can cancel later |
| MMS_5G220B5GB15M50GB_V7_TH.jpeg | TH | error | VAT phrase missing | 220 บ. | 220 บ. (รวม VAT) |
| MMS_5G220B5GB15M50GB_V7_TH.jpeg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| MMS_5G220B5GB15M50GB_V7_TH.jpeg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| MMS_5G220B5GB15M50GB_V7_TH.jpeg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| PNS_5G220B5GB15M50GB_V2_TH.jpeg | TH | error | VAT phrase missing | 220 บ. | 220 บ. (รวม VAT) |
| PNS_5G220B5GB15M50GB_V2_TH.jpeg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| PNS_5G220B5GB15M50GB_V2_TH.jpeg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| PNS_5G220B5GB15M50GB_V2_TH.jpeg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| PNS_5G220B5GB15M50GB_V3_TH.jpg | TH | error | VAT phrase missing | 70 บ. | 70 บ. (รวม VAT) |
| PNS_5G220B5GB15M50GB_V3_TH.jpg | TH | error | VAT phrase missing | 220 บ. | 220 บ. (รวม VAT) |
| PNS_5G220B5GB15M50GB_V3_TH.jpg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| PNS_5G220B5GB15M50GB_V3_TH.jpg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| PNS_5G220B5GB15M50GB_V3_TH.jpg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| PNS_5G220B5GB15M50GB_V4_TH.jpeg | TH | error | VAT phrase missing | 220 บ. | 220 บ. (รวม VAT) |
| PNS_5G220B5GB15M50GB_V4_TH.jpeg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| PNS_5G220B5GB15M50GB_V4_TH.jpeg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| PNS_5G220B5GB15M50GB_V4_TH.jpeg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| PNS_5G220B5GB15M50GB_V5_TH.jpg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| PNS_5G220B5GB15M50GB_V5_TH.jpg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| PNS_5G220B5GB15M50GB_V5_TH.jpg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| PNS_5G220B5GB15M50GB_V6_TH.jpeg | TH | error | VAT phrase missing | 220 บ. | 220 บ. (รวม VAT) |
| PNS_5G220B5GB15M50GB_V6_TH.jpeg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| PNS_5G220B5GB15M50GB_V6_TH.jpeg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| PNS_5G220B5GB15M50GB_V6_TH.jpeg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |
| PNS_5G220B5GB15M50GB_V7_TH.jpg | TH | error | VAT phrase missing | 220 บ. | 220 บ. (รวม VAT) |
| PNS_5G220B5GB15M50GB_V7_TH.jpg | TH | warning | End date missing | (none) | 17 ต.ค. 2569 |
| PNS_5G220B5GB15M50GB_V7_TH.jpg | TH | warning | ReelShort month-4 charge not disclosed | (none) | เดือนที่ 4 ค่าบริการ 39 บ./เดือน |
| PNS_5G220B5GB15M50GB_V7_TH.jpg | TH | warning | ReelShort cancel-later not disclosed | (none) | ยกเลิกได้ภายหลัง |

## Notes on the check

- Info-level notes (for example "number has no unit" on "100 voice mins") are left out of this doc.
- For postpaid images the validator also emits an R7 warning "No offer end date on the creative". It fires because the correct date 9 Oct is absent, while the image does print a wrong date. The R13 end-date error already covers that case, so the warning is left out of the postpaid table.
- Rerun with `LIVE=1 pytest tests/test_creative_qa_live.py` for the extraction and QA smoke tests.
