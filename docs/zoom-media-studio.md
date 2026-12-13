# Zoom Media Studio

## Purpose

Provide a restricted-access library for Zoom recordings, transcripts, meeting notes, and review-ready social clips without placing customer media in GitHub or a public folder.

## System boundaries

| Layer | Holds | Must not hold |
| --- | --- | --- |
| T9 archive | Original media and local verification records | The only surviving copy of an original |
| Restricted-access Google Drive media library | Verified cloud copies and reviewable clips | Public or link-editable raw recordings |
| This GitHub repository | Code, generic configuration, redacted documentation | Media, transcripts, chat logs, customer names, hashes, or Drive IDs |
| Daily clip review | Only screened clip candidates | Publication or raw-media uploads |

## Ingest contract

1. Copy a completed recording to the T9 archive.
2. Verify file count, size, SHA-256, and required companions such as audio, transcript, and chat export.
3. Upload the verified set to the matching restricted-access Drive folder.
4. Write a local-only manifest with source and cloud identifiers.
5. Keep the T9 original. Never release, move, or delete it through this workflow.

## Clip workflow

1. The existing daily Zoom review inspects newly completed local recordings.
2. It excludes customer conversations, personal information, CRM/screen content, pricing, financing, incentives, savings claims, employee/pay material, and other non-public material.
3. Only review-screened candidates enter the internal clip review queue.
4. Generated vertical clips and captions go to the review-ready lane.
5. A person approves any public posting. This system does not publish.

## Operating cost

The repository and local catalog are free. Drive storage and model/video-processing usage depend on the connected account and provider; never label them free without a current account/quota check.
