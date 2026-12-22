import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import {
  faCircleCheck,
  faCircleInfo,
  faTriangleExclamation,
} from '@fortawesome/free-solid-svg-icons';
import type { Finding } from '../api';
import { episodeNumber, formatRelative, nextStep, statusOf } from '../format';
import { Label, Modal } from '../Components/ui';

const ICONS = { ok: faCircleCheck, info: faCircleInfo, warning: faTriangleExclamation };

export function FindingDetails({ finding, onClose }: { finding: Finding; onClose: () => void }) {
  const status = statusOf(finding);
  const title =
    finding.kind === 'episode'
      ? `${finding.groupTitle} - ${episodeNumber(finding)} - ${finding.title}`
      : `${finding.title}${finding.year ? ` (${finding.year})` : ''}`;
  return (
    <Modal title={title} onClose={onClose}>
      <p>
        <Label tone={status.tone}>{status.text}</Label> {finding.explanation}
      </p>
      <h3>What Harvestarr checked</h3>
      <dl className="evidence">
        {finding.evidence.map((item) => (
          <div key={item.label}>
            <dt>
              <FontAwesomeIcon
                icon={ICONS[item.verdict]}
                className={`verdict-${item.verdict}`}
                fixedWidth
              />
              {item.label}
            </dt>
            <dd>{item.value}</dd>
          </div>
        ))}
      </dl>
      <h3>What you can do</h3>
      <p>{nextStep(finding)}</p>
      <p className="muted">
        Harvestarr only reads from {finding.applicationName} in this version. It will not add,
        search for or download anything. Last checked {formatRelative(finding.lastSeenAt)}, first
        seen {formatRelative(finding.firstSeenAt)}.
      </p>
    </Modal>
  );
}
