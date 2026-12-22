import { useMutation, useQueryClient } from '@tanstack/react-query';
import { request, useCookies } from '../api';
import { Alert } from '../Components/ui';
import { formatRelative } from '../format';

export function CookiesFiles({ locked }: { locked: boolean }) {
  const client = useQueryClient();
  const { data, error } = useCookies();
  const onSuccess = () => client.invalidateQueries({ queryKey: ['streams', 'cookies'] });
  const add = useMutation({
    mutationFn: async (file: File) =>
      request('PUT', `stream/cookies/${encodeURIComponent(file.name)}`, {
        content: await file.text(),
      }),
    onSuccess,
  });
  const remove = useMutation({
    mutationFn: (name: string) => request('DELETE', `stream/cookies/${encodeURIComponent(name)}`),
    onSuccess,
  });
  const problem = error ?? add.error ?? remove.error;
  return (
    <>
      <h2 className="section-title">Cookies Files</h2>
      <p className="muted">
        For videos that need a login. Export one from your browser in the Netscape format, best from
        a separate account. A file with the same name is replaced.
      </p>
      {data?.map((file) => (
        <div key={file.name} className="inline cookies">
          <span>{file.name}</span>
          <span className="muted">Changed {formatRelative(file.changedAt)}</span>
          <button
            type="button"
            className="button"
            aria-label={`Delete ${file.name}`}
            disabled={locked || remove.isPending}
            onClick={() => remove.mutate(file.name)}
          >
            Delete
          </button>
        </div>
      ))}
      <label className="field">
        <span>Add a File</span>
        <input
          type="file"
          accept=".txt,text/plain"
          disabled={locked || add.isPending}
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = '';
            if (file) add.mutate(file);
          }}
        />
      </label>
      {problem && <Alert tone="danger">{problem.message}</Alert>}
    </>
  );
}
