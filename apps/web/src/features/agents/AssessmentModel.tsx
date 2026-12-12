import { useQuery } from '@tanstack/react-query';
import type { components } from '../../lib/identity.generated';
import { api, unwrap, type Session } from '../../lib/identity-api';

export type Model = components['schemas']['AssessmentModel'];
export const localModel = 'local-deterministic' satisfies Model;

const labels: Record<Model, string> = {
  'local-deterministic': 'Local rules',
  'gemma-4-26b': 'UIT Gemma 4 26B-A4B',
  'qwen3.8-27b': 'UIT Qwen3.8-27B',
};

export function modelLabel(model: Model) {
  return labels[model];
}

export function AssessmentModel({
  session,
  value,
  onChange,
}: {
  session: Session;
  value: Model;
  onChange: (model: Model) => void;
}) {
  const query = useQuery({
    queryKey: ['assessment-models', session.user.id],
    queryFn: async ({ signal }) =>
      unwrap(await api.GET('/agent/models', { signal })),
    retry: false,
  });
  const options = query.data?.models ?? [localModel];
  return (
    <label className="field">
      Assessment model
      <select
        value={value}
        onChange={(event) => {
          const selected = options.find(
            (model) => model === event.target.value,
          );
          if (selected) onChange(selected);
        }}
      >
        {options.map((model) => (
          <option key={model} value={model}>
            {labels[model]}
          </option>
        ))}
      </select>
    </label>
  );
}
