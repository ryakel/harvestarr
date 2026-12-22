import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { type ImportReport, request } from '../api';
import { Alert, Modal } from '../Components/ui';

export function ImportConfig({ onClose }: { onClose: () => void }) {
  const client = useQueryClient();
  const [content, setContent] = useState('');
  const [automatic, setAutomatic] = useState(false);
  const preview = useMutation({
    mutationFn: (text: string) =>
      request<ImportReport>('POST', 'stream/import/preview', { content: text }),
  });
  const run = useMutation({
    mutationFn: () => request<ImportReport>('POST', 'stream/import', { content, automatic }),
    onSuccess: () => client.invalidateQueries(),
  });
  const report = run.data ?? preview.data;
  const problem = run.error ?? preview.error;
  return (
    <Modal
      title="Import config.yml"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="button" onClick={onClose}>
            {run.data ? 'Close' : 'Cancel'}
          </button>
          {!run.data && (
            <button
              type="button"
              className="button button-primary"
              disabled={!preview.data?.changes.length || run.isPending}
              onClick={() => run.mutate()}
            >
              Import
            </button>
          )}
        </>
      }
    >
      {!run.data && (
        <>
          <label className="field">
            <span>File</span>
            <input
              type="file"
              accept=".yml,.yaml"
              onChange={async (event) => {
                const file = event.target.files?.[0];
                preview.reset();
                run.reset();
                if (!file) return;
                const text = await file.text();
                setContent(text);
                preview.mutate(text);
              }}
            />
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={automatic}
              onChange={(event) => setAutomatic(event.target.checked)}
            />
            Make the streams automatic
          </label>
          <small className="muted">
            Stream Harvestarr always downloads by itself. Stop it first, or both will. You can also
            do this later, for one stream at a time.
          </small>
        </>
      )}
      {problem && <Alert tone="danger">{problem.message}</Alert>}
      {run.data && <Alert tone="success">Imported</Alert>}
      {report && (
        <>
          <Lines title={run.data ? 'Changed' : 'Will Change'} lines={report.changes} />
          {!report.changes.length && <p>There is nothing to change.</p>}
          <Lines title="Left Out" lines={report.skipped} />
          <Lines title="Please Note" lines={report.notes} />
          <Lines title="Already Here" lines={report.unchanged} />
        </>
      )}
    </Modal>
  );
}

function Lines({ title, lines }: { title: string; lines: string[] }) {
  if (!lines.length) return null;
  return (
    <>
      <h3>{title}</h3>
      <ul>
        {lines.map((line, index) => (
          <li key={index}>{line}</li>
        ))}
      </ul>
    </>
  );
}
