# U1 ContextOS — Forge app

U1 ContextOS is a Jira issue-panel app that assembles an evidence-linked context snapshot and produces a recommendation without changing work or granting an agent authority.

## Current implementation

- Forge jira:issuePanel module using modern UI Kit (render: native).
- Reads the current Jira issue as the installing user.
- Displays issue identity, summary, status, owner, reporter, priority, labels, update time, and linked work items.
- Flags missing ownership and linked work requiring dependency review.
- Produces a recommendation-only response and a SHA-256 receipt over the evidence and recommendation.
- No Jira writes, no autonomous execution, and no model-generated permissions.

## Requirements and setup

Requires Node.js 20+, an Atlassian developer account, a Jira development site, and Forge CLI.

From this directory, run: npm install; install the Forge CLI with npm install -g @forge/cli; then run forge login, forge register, forge lint, forge deploy, and forge install. Select Jira when prompted. Grant read:jira-work and install on a development site. Open a Jira issue and add/open the U1 ContextOS issue panel.

## Current boundaries

This initial slice consumes Jira issue context only. It does not yet integrate the Teamwork Graph API, Confluence, Rovo agents, or an MCP server. The receipt is an integrity digest returned to the panel, not a durable external audit log. Those are next integration milestones, not claimed capabilities.

## Design rule

**Interpretation is not authorization.** The panel can explain what appears to be true and recommend what to do next. It cannot perform the action.
