# BizLens AI user guide

BizLens researches a company from its public website. It runs only on your computer.

## What the labels mean

| Label | Meaning |
|---|---|
| **Verified by you** | You read the quotes and approved the statement. Only you can set this. |
| **Unverified** | It passed the automatic checks. This is not proof. The small text shows its kind, such as "Company-stated" or "Interpretation". |
| **Needs review** | Some wording in the statement is not in its quotes. Often a fair paraphrase, sometimes an unsupported detail. |
| **Hypothesis** | A possibility to investigate. |
| **Rejected by you** | You rejected it. It is left out of exported report sections and comparisons. |
| **Not analyzed yet** | No analysis has asked about this. |
| **Not found in the analyzed text** | It was asked, and nothing was proposed from the text that was sent. |
| **Not verified** | Something was proposed but failed the checks. |

The automatic checks confirm that each quote exists on the saved page and screen
the wording. **They cannot judge whether a quote really supports a statement.**
That is your job when you review it.

## Research workflow

1. **Add a company** in the Workspace. Options: maximum pages, and up to five
   other official pages (for example an investor site).
2. **Watch progress.** You can cancel; a cancelled or interrupted collection saves
   nothing. If a site refuses automated visitors, BizLens says so and stops.
3. **Run analysis.** The preview shows the exact text that would be sent. Nothing
   is sent until you tick the box and press **Send one request**. Each
   confirmation works once. The steps are: company analysis, then SWOT, then
   business insights (one request each). SWOT and insights need at least three
   usable statements.
4. **Review.** On Evidence, open the quotes and source link, then mark each
   statement verified or reject it. Add a note if useful. You can clear a
   decision. Every change is kept in the review history.
5. **Competitors.** Add them yourself, or from a comparison line found on a
   collected page. They stay hypotheses until you confirm or reject them. Collect
   a competitor's website to give it a profile.
6. **Compare** two to four companies. Nothing is scored or ranked. Prices are
   compared only when each company has a pricing statement you verified, and
   currency and billing period match.
7. **History.** Each saved company analysis is a version. Open any version or
   compare two, without any AI request. A decision carries to a new version only
   when the statement and all its quotes are identical.
8. **Export** from Reports: printable report, HTML, JSON or CSV datasets.

## Saving a PDF

Choose **Print / save as PDF**, then your browser's Print command (Ctrl+P), and
select "Save as PDF". Turn off the browser's own headers and footers; the report
has its own page numbers (supported by current Chrome and Edge).

## How to test each feature

| Feature | Try | Expect |
|---|---|---|
| Collection | Add `https://learnwebscraping.dev/practice/ecommerce/` with 5 pages | Progress, then "Saved 5 page(s)" |
| Cancel | Start it again with 30 pages, press Cancel | "Nothing from this collection was saved" |
| Refusal | Add `https://www.swiggy.com` | On 2026-11-29 it answered HTTP 403; nothing is saved |
| Private address | Add `http://127.0.0.1` | Refused before any job starts |
| Search and filters | Workspace search for `boot` | Only Boot.dev |
| Review | Verify one Boot.dev statement, open Evidence | "Verified by you" and a history entry |
| Versions | Boot.dev, Research history, open version 1, then compare 1 and 2 | Older banner; changed states listed |
| Competitors | Add the practice shop as a competitor of Boot.dev, confirm, compare | "You confirmed these as competitors"; gaps shown |
| Charts | Boot.dev overview | Hover bars, open "View as table", select a square |
| Export | Reports, each format | Files download; the PDF has a cover and page numbers |
| Preview | Boot.dev, Run analysis | Preview only; nothing sent |

## Gemini free tier

- Only `gemini-3.5-flash-lite` (default) and `gemini-3.8-flash`, listed free on
  2026-11-29. Recheck Google's pricing page; BizLens cannot notice changes.
- **A free-tier model is billed if the key's project has billing enabled.**
  BizLens cannot check this. Keep billing off.
- One request per confirmed step. No retries, no fallback, no other provider.
  When quota runs out, it stops with a message.
- Google may use free-tier content to improve its products and people may review
  it. Check the preview for personal information.
- Google's terms require users to be 18 or older, and require paid services for
  apps offered to users in the EEA, Switzerland or the UK.
