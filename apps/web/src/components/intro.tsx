'use client';

import { useState } from 'react';
import { preload } from 'react-dom';
import { ArrowRight } from 'lucide-react';
import { useApp } from './providers';

// Original single-stroke lettering for the three lines of the masthead.
const letters: Record<string, [number, string]> = {
  T: [45, 'M0 6H45M22.5 6V65'],
  u: [42, 'M4 22V44a17 17 0 0 0 34 0V22M38 43V65'],
  r: [33, 'M4 22V65M5 38L32 22'],
  n: [42, 'M4 65V22M4 43a17 17 0 0 1 34 0V65'],
  f: [27, 'M5 65V18Q5 6 18 6H26M5 26H25'],
  a: [44, 'M40 22V65M40 43a18 18 0 1 0-36 0 18 18 0 1 0 36 0'],
  i: [32, 'M1 33L16 25V61M0 61H32'],
  l: [19, 'M5 2V61H19'],
  e: [43, 'M39 52A18.5 18.5 0 1 1 37.5 33L7 53'],
  s: [35, 'M31 34C30 21 5 21 5 33C5 46 31 39 31 52C31 65 5 64 4 51'],
  t: [26, 'M4 2V61H26M4 25H26'],
  o: [44, 'M40 43a18 18 0 1 0-36 0 18 18 0 1 0 36 0'],
  v: [42, 'M4 23L21 61H22L38 23'],
  d: [44, 'M40 2V65M40 43a18 18 0 1 0-36 0 18 18 0 1 0 36 0'],
  x: [42, 'M4 24L38 63M4 63L38 24'],
  '.': [15, ''],
  ' ': [18, ''],
};

const lines = ['Turn failures', 'into verified', 'fixes.'];
function DisplayTitle() {
  return (
    <h1 className="display-title">
      <span className="sr-only">{lines.join(' ')}</span>
      <svg viewBox="0 0 502 244" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="7.5">
        {lines.map((line, row) => {
          let offset = 2;
          return (
            <g
              key={line}
              className={row === lines.length - 1 ? 'title-accent' : undefined}
              transform={`translate(0 ${row * 86 + 3})`}
            >
              {Array.from(line, (letter, index) => {
                const [width, path] = letters[letter];
                const x = offset;
                offset += width + 3.1;
                return (
                  <g key={index} transform={`translate(${x} 0)`}>
                    {path && <path d={path} />}
                    {letter === 'i' && <circle cx="15.5" cy="6" r="7.5" stroke="none" fill="currentColor" />}
                    {letter === '.' && <circle cx="7" cy="57" r="7.5" stroke="none" fill="currentColor" />}
                  </g>
                );
              })}
            </g>
          );
        })}
      </svg>
    </h1>
  );
}

const stages = [
  'Incident detection',
  'Trace analysis',
  'Source inspection',
  'Reproduction',
  'Patch proposal',
  'Verification',
];

export function Intro() {
  preload('/lens.webp', { as: 'image' });
  const { config } = useApp();
  const [stage, setStage] = useState(0);
  return (
    <section className="intro" aria-label="FaultLens introduction">
      <div className="optics" aria-hidden="true" />
      <div className="intro-copy">
        <p className="index-label">
          <span>( 01 )</span> Autonomous incident investigation
        </p>
        <DisplayTitle />
        <p className="intro-summary">
          Trace a failed request across services, reproduce the bug and review a tested patch with the
          evidence behind it.
        </p>
        <div className="intro-actions">
          <a href="#workspace" className="explore">
            <span>Open workspace</span>
            <i>
              <ArrowRight size={17} />
            </i>
          </a>
          <a
            href="https://github.com/arpitkjaiswal/FaultLens#quick-start"
            target="_blank"
            rel="noreferrer"
            className="doc-link"
          >
            Read documentation
          </a>
        </div>
        <p className="intro-foot">
          <span>{config.mode === 'demo' ? 'Simulated demo' : 'Developer workspace'}</span>Human approval
          required
        </p>
      </div>
      <button
        className="annotation"
        onClick={() => setStage((stage + 1) % stages.length)}
        aria-label={`Investigation stage ${stage + 1}, ${stages[stage]}. Show next stage`}
      >
        <svg viewBox="0 0 128 64" aria-hidden="true">
          <path d="M7 56L54 9H128" stroke="currentColor" strokeWidth="1" fill="none" />
          <circle cx="7" cy="56" r="10" fill="var(--accent)" fillOpacity=".21" />
          <circle className="marker" cx="7" cy="56" r="3.2" fill="var(--accent)" />
        </svg>
        <span className="art-label">
          FaultLens workflow <b>· 0{stage + 1} / 06</b>
        </span>
        <strong key={stage}>{stages[stage]}</strong>
      </button>
    </section>
  );
}
