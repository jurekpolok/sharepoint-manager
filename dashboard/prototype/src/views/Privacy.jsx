// Privacy: why the tool scans, what it keeps and for how long, and who to ask. The facts are the product's defaults
// (docs/architecture.md, section 6); the organisation's own details come from config.json.

import { Link } from '@heroui/react';
import { config } from '../lib/config.js';
import { data } from '../data/index.js';
import { PageHead, Panel } from '../components/ui.jsx';

// Names in Log Analytics: 90 days (table retention). Ids only there: names stay in the findings table, which drops
// a row when its finding closes. The sample data has no backend and shows the product default.
const stored = () => [
  ['Counts and sizes per site, library and file type', '2 years'],
  ['Site names and addresses', '2 years'],
  ['Names and links of flagged files', data.namesInLogs === false ? 'While flagged' : '90 days'],
  ['Your name with each dashboard action', '1 year'],
];

const NEVER = [
  'File contents: no file is ever opened',
  'Who created or changed a file',
  'Sharing and permissions',
  'OneDrive',
  'Names of other files, and of deleted items',
];

export default function Privacy() {
  const { privacyController: controller, privacyContact: contact, privacyNotice: notice } = config;
  return (
    <>
      <PageHead title="Privacy" lede="Scanned only to organise storage. File contents are never read." />
      <div className="grid-2">
        <Panel title="What is stored">
          <dl className="thresholds">
            {stored().map(([what, kept]) => [<dt key={`${what}-t`}>{what}</dt>, <dd key={`${what}-d`}>{kept}</dd>])}
          </dl>
        </Panel>
        <Panel title="Never read or stored">
          <ul className="stored-list">{NEVER.map((line) => <li key={line}>{line}</li>)}</ul>
        </Panel>
        <Panel title="Who can see it">
          <ul className="stored-list">
            <li>Only members of the dashboard group. Operators may also move flagged files to the recycle bin.</li>
            <li>Alerts include no file or user names.</li>
            <li>Everything stays in the organisation’s own Azure subscription.</li>
          </ul>
        </Panel>
        <Panel title="Questions">
          <ul className="stored-list">
            {controller ? <li>Responsible: {controller}</li> : null}
            {contact ? <li>Contact <Link href={`mailto:${contact}`}>{contact}</Link></li> : <li>Ask your administrator.</li>}
            {notice ? <li><Link href={notice} target="_blank" rel="noreferrer">Full privacy notice</Link></li> : null}
          </ul>
        </Panel>
      </div>
    </>
  );
}
