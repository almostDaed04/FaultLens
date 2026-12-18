'use client';

import { useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, Check, Clock3, CodeXml, FlaskConical, LoaderCircle, Repeat2 } from 'lucide-react';
import type { Scenario } from '@/lib/api/client';
import { useApp } from './providers';

const scenarios = [
  {id: 'retry', title: 'Duplicate charge', code: 409, icon: Repeat2,
    detail: 'Retry a checkout with the same key. Payment creates a second charge.'},
  {id: 'timeout', title: 'Payment timeout', code: 504, icon: Clock3,
    detail: 'Give Order 20 ms to wait for a payment that takes 120 ms.'},
  {id: 'schema', title: 'Schema mismatch', code: 500, icon: CodeXml,
    detail: 'Rename charge_id in the Payment response and watch Order reject it.'},
] as const;

export function CheckoutLab() {
  const {api, setEnvironment} = useApp();
  const router = useRouter();
  const cache = useQueryClient();
  const key = useRef<string | null>(null);
  const [selected, select] = useState<Scenario>('retry');
  const [auto, setAuto] = useState(true);
  const info = useQuery({
    queryKey: ['checkout-lab'],
    enabled: !!api.labInfo && !!api.triggerCheckout,
    queryFn: ({signal}) => api.labInfo!(signal),
    retry: false,
  });
  const trigger = useMutation({
    mutationFn: async () => {
      key.current ??= crypto.randomUUID();
      return api.triggerCheckout!(selected, key.current, auto);
    },
    onSuccess: item => {
      key.current = null;
      setEnvironment('all');
      cache.setQueryData(['incident', item.id], item);
      void cache.invalidateQueries({queryKey: ['incidents']});
      router.push('/incidents/' + encodeURIComponent(item.id));
    },
  });

  if (!info.data) return null;
  const current = scenarios.find(s => s.id === selected)!;
  return <section className="checkout-lab" aria-label="Checkout lab">
    <div className="lab-header">
      <h2><FlaskConical size={17}/> Checkout lab</h2>
      <span>{info.data.runner === 'docker' ? 'Docker' : 'Local Python'} · LangGraph · {info.data.model_configured ? 'Model enabled' : 'Local repair rules'}{info.data.db_backend ? ` · ${info.data.db_backend}` : ''}{info.data.queue_backend ? ` · ${info.data.queue_backend}` : ''}</span>
    </div>
    <div className="lab-options" role="group" aria-label="Choose a failure">
      {scenarios.map(s => <button type="button" key={s.id}
        aria-pressed={s.id === selected} disabled={trigger.isPending}
        onClick={() => {select(s.id); key.current = null; trigger.reset();}}>
        <s.icon size={16}/>{s.title}<code>{s.code}</code>
      </button>)}
    </div>
    <div className="lab-action">
      <div><p>{current.detail}</p>
        <label><input type="checkbox" checked={auto} disabled={trigger.isPending}
          onChange={e => {setAuto(e.target.checked); key.current = null; trigger.reset();}}/>
          <Check size={12}/> Investigate automatically</label>
      </div>
      <button className="button primary" disabled={trigger.isPending || trigger.isSuccess}
        onClick={() => trigger.mutate()}>
        {trigger.isPending ? <><LoaderCircle className="spin" size={15}/> Running checkout…</>
          : <>Trigger failure <ArrowRight size={15}/></>}
      </button>
    </div>
    {trigger.error && <p className="inline-error" role="alert">{trigger.error.message}</p>}
  </section>;
}
