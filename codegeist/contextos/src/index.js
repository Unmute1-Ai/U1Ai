import Resolver from '@forge/resolver';
import api, { route } from '@forge/api';
import { createHash } from 'node:crypto';

const resolver = new Resolver();

resolver.define('getIssueContext', async ({ context }) => {
  const issueKey = context?.extension?.issue?.key;
  if (!issueKey) return { ok: false, error: 'No Jira issue is available in this context.' };

  const response = await api.asUser().requestJira(
    route`/rest/api/3/issue/${issueKey}?fields=summary,description,status,assignee,reporter,priority,labels,issuetype,project,updated,issuelinks`
  );
  if (!response.ok) {
    return { ok: false, error: `Jira returned ${response.status}. Check the installing user's access to this issue.` };
  }

  const raw = await response.json();
  const fields = raw.fields ?? {};
  const links = (fields.issuelinks ?? []).map((link) => ({
    key: link.outwardIssue?.key ?? link.inwardIssue?.key ?? null,
    relation: link.type?.name ?? 'Related',
    summary: link.outwardIssue?.fields?.summary ?? link.inwardIssue?.fields?.summary ?? '',
    status: link.outwardIssue?.fields?.status?.name ?? link.inwardIssue?.fields?.status?.name ?? 'Not supplied',
  })).filter((link) => link.key);

  const assignee = fields.assignee?.displayName ?? null;
  const status = fields.status?.name ?? 'Unknown';
  const warnings = [];
  if (!assignee) warnings.push('No assignee is recorded. Ownership is unresolved.');
  if (links.length) warnings.push(`${links.length} linked work item(s) need dependency review.`);

  let recommendation = 'Confirm the owner, dependencies, and acceptance criteria before advancing this work.';
  if (!assignee) recommendation = 'Assign a responsible owner before treating this work as ready.';
  else if (/blocked/i.test(status)) recommendation = 'Resolve the blocking condition and record the decision before resuming.';
  else if (/done|closed|resolved/i.test(status)) recommendation = 'Verify the outcome and capture the evidence that demonstrates completion.';
  else if (/progress/i.test(status)) recommendation = 'Review linked work and acceptance criteria before the next transition.';

  const evidence = {
    issueKey: raw.key,
    summary: fields.summary ?? '',
    project: fields.project?.name ?? '',
    issueType: fields.issuetype?.name ?? '',
    status,
    assignee,
    reporter: fields.reporter?.displayName ?? null,
    priority: fields.priority?.name ?? null,
    labels: fields.labels ?? [],
    updated: fields.updated ?? null,
    links,
  };
  const generatedAt = new Date().toISOString();
  const receiptPayload = JSON.stringify({
    schema: 'u1-contextos-receipt/0.1',
    generatedAt,
    evidence,
    warnings,
    recommendation,
    authority: 'recommendation-only',
  });
  const receiptHash = createHash('sha256').update(receiptPayload).digest('hex');

  return {
    ok: true,
    evidence,
    warnings,
    recommendation,
    authority: 'Recommendation only. This app does not change Jira issues or grant agent permissions.',
    receipt: { schema: 'u1-contextos-receipt/0.1', hash: receiptHash, algorithm: 'SHA-256', generatedAt },
  };
});

export const handler = resolver.getDefinitions();
