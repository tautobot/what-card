# PRODUCT_PROFILE.md

> **Provenance:** No PRODUCT_PROFILE.md existed when pyrx-fullstack-dev built the initial
> card-search app (2026-08-20). Created from the global template with values inferred from
> the task brief and the reference project (ls-1x). Adapted for this product: a football
> trading-card search tool, no AI, internal tool. Review and correct where inference was wrong.

---

## Product Identity

| Field | Value |
|-------|-------|
| **Product name** | what-card |
| **One-liner** | A Streamlit tool to search football (soccer) trading cards across marketplaces (eBay + cardhobby), with player-name autocomplete and active/sold filters |
| **Stage** | early (initial build) |

## Classification

| Axis | Value |
|------|-------|
| **Application type** | web app |
| **System class** | internal tool |
| **Platform posture** | web-first |
| **Industry vertical** | generic horizontal SaaS (collectibles / trading cards) |
| **Audience type** | practitioners (single operator / small group of card collectors) |

## AI Scope

| Field | Value |
|-------|-------|
| **AI role** | none |
| **AI surfaces** | none — autocomplete is prefix/substring matching over a static name list; results are marketplace data parsed as-is |
| **Models in use** | none |

## Regulatory Posture

| Field | Value |
|-------|-------|
| **Regulated vertical?** | No |
| **Applicable regulations** | none identified |
| **Data sensitivity** | internal (public marketplace data; no user accounts, no PII stored) |
| **Compliance gates active?** | No |

## Success Metrics

| Priority | Metric | Current | Target | Why this matters |
|----------|--------|---------|--------|-----------------|
| 1 | App starts + renders with no runtime error | Achieved | Maintained | Core operational goal |
| 2 | Autocomplete responsiveness on a large name list | ~88k names, top-20 caps | Maintained | Usable typeahead |
| 3 | Provider resilience (a failing marketplace never crashes the UI) | Achieved (returns [] + logged reason) | No regressions | Marketplace HTML/APIs change; must degrade gracefully |

## Distribution Channels

| Channel | Active? | Notes |
|---------|---------|-------|
| Local / self-hosted Streamlit | Yes | Primary |
| Streamlit Community Cloud | Possible | Works, but eBay 403s Cloud IPs; cardhobby active works. Set `CARD_HTTP_PROXY` for eBay. |

## Documentation Posture

| Doc type | Needed? | Notes |
|----------|---------|-------|
| README | Yes | Install + run + `.env` table + data sources + provider limitations (kept current) |
| API Reference | No | No public HTTP API — Streamlit UI only |
| User Guide | Later | Single-operator tool; README suffices |
| CLAUDE.md | Yes | Auto-generated on this build |
| Changelog | Optional | Git history is the changelog |

## Agent Roster Configuration

| Agent | Status | Justification |
|-------|--------|---------------|
| pyrx-fullstack-dev | Active | Backend/providers + Streamlit implementation |
| pyrx-qa | Active | Quality gate |
| pyrx-em | Optional | Small single-repo tool; activate for larger planning |
| pyrx-designer | Not used | No custom design beyond Streamlit defaults |
| pyrx-docs | Optional | No public API; README maintained inline by dev |
| pyrx-content | Not used | No marketing surface |
| pyrx-native-dev | Not used | No native client |

## Conditional Triggers

| Condition | Action | Status |
|-----------|--------|--------|
| A third marketplace provider is added | Add its parser + fixture tests, document in README | Not yet |
| eBay Browse/Finding API keys become available | Swap the HTML scraper for the official API (more reliable, sold data) | Not yet |
| cardhobby sold-endpoint signing is reversed | Enable sold listings for cardhobby | Not yet |
| A public HTTP API is added | Activate pyrx-docs for API reference | Not yet |

## Last Reviewed

| Field | Value |
|-------|-------|
| **Last reviewed** | 2026-08-20 |
| **Next review** | when any conditional trigger fires |
| **Reviewed by** | pyrx-fullstack-dev (auto-created; unverified by human) |
