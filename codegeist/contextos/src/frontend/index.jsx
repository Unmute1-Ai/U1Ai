import React, { useEffect, useState } from 'react';
import ForgeReconciler, { Badge, Box, Button, Heading, Inline, SectionMessage, Spinner, Stack, Text } from '@forge/react';
import { invoke } from '@forge/bridge';

function ContextPanel() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    setError('');
    try {
      const result = await invoke('getIssueContext');
      if (!result?.ok) setError(result?.error ?? 'Unable to load issue context.');
      else setData(result);
    } catch {
      setError('The context request failed. Check Forge logs and Jira permissions.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  if (loading) return <Stack space="space.200"><Spinner /><Text>Building the issue context…</Text></Stack>;
  if (error) return <SectionMessage appearance="warning"><Stack space="space.100"><Text>{error}</Text><Button onClick={load}>Retry</Button></Stack></SectionMessage>;
  if (!data) return null;

  const item = data.evidence;
  return (
    <Stack space="space.300">
      <Inline alignBlock="center" spread="space-between">
        <Heading size="large">U1 ContextOS</Heading>
        <Badge appearance="discovery">Read-only</Badge>
      </Inline>
      <Text>{item.issueKey} · {item.project} · {item.issueType}</Text>
      <Heading size="medium">{item.summary}</Heading>
      <Inline space="space.100" alignBlock="center">
        <Badge appearance="information">{item.status}</Badge>
        {item.priority ? <Badge>{item.priority}</Badge> : null}
      </Inline>
      <Box background="color.background.neutral" padding="space.200" borderRadius="medium">
        <Stack space="space.100">
          <Heading size="small">Known context</Heading>
          <Text>Owner: {item.assignee ?? 'Unassigned'}</Text>
          <Text>Reporter: {item.reporter ?? 'Not available'}</Text>
          <Text>Last updated: {item.updated ? new Date(item.updated).toLocaleString() : 'Not available'}</Text>
          <Text>Labels: {item.labels.length ? item.labels.join(', ') : 'None'}</Text>
        </Stack>
      </Box>
      <Heading size="medium">Dependencies</Heading>
      {item.links.length ? item.links.map((link) => (
        <Box key={link.key} padding="space.100" background="color.background.neutral" borderRadius="small">
          <Text>{link.key} · {link.relation}</Text>
          <Text>{link.summary || 'Summary unavailable'} · {link.status}</Text>
        </Box>
      )) : <Text>No linked work items were returned by Jira.</Text>}
      <Heading size="medium">U1 recommendation</Heading>
      <SectionMessage appearance={data.warnings.length ? 'warning' : 'information'}>
        <Stack space="space.100">
          <Text>{data.recommendation}</Text>
          {data.warnings.map((warning) => <Text key={warning}>{warning}</Text>)}
        </Stack>
      </SectionMessage>
      <SectionMessage appearance="discovery"><Text>{data.authority}</Text></SectionMessage>
      <Heading size="small">Glass Box receipt</Heading>
      <Text>SHA-256 · {data.receipt.hash}</Text>
      <Text>Generated {new Date(data.receipt.generatedAt).toLocaleString()}</Text>
      <Button appearance="subtle" onClick={load}>Refresh context</Button>
    </Stack>
  );
}

ForgeReconciler.render(<ContextPanel />);
