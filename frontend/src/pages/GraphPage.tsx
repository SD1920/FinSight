import { useState, useEffect, useMemo } from 'react';
import {
  forceSimulation,
  forceLink,
  forceManyBody,
  forceCenter,
  forceCollide,
  type SimulationNodeDatum,
} from 'd3-force';
import { getCompanies, getGraph } from '../api/client';
import type { GraphResponse, GraphNode } from '../types/api';
import { Alert } from '../components/ui/Alert';
import { Spinner } from '../components/ui/Spinner';

const W = 880;
const H = 560;

// node palette by type / entity label
function nodeColor(n: GraphNode): string {
  if (n.type === 'company') return '#2563eb';
  if (n.type === 'filing') return '#16a34a';
  switch (n.label) {
    case 'ORG': return '#7c3aed';
    case 'PERSON': return '#db2777';
    case 'GPE': return '#0891b2';
    case 'PRODUCT': return '#ea580c';
    default: return '#64748b';
  }
}

function nodeRadius(n: GraphNode): number {
  if (n.type === 'company') return 16;
  if (n.type === 'filing') return 11;
  const deg = n.degree ?? 1;
  return Math.min(9, 5 + Math.log2(1 + deg));
}

function displayName(n: GraphNode): string {
  const raw =
    n.type === 'entity' ? (n.text || n.id.replace(/^ORG_/, '')) : n.id;
  const clean = raw.replace(/\s+/g, ' ').trim();
  return clean.length > 20 ? clean.slice(0, 19) + '…' : clean;
}

interface LaidOutNode extends GraphNode, SimulationNodeDatum {
  x: number;
  y: number;
}

const LEGEND = [
  { color: '#2563eb', label: 'Company' },
  { color: '#16a34a', label: 'Filing' },
  { color: '#7c3aed', label: 'Organisation' },
  { color: '#db2777', label: 'Person' },
  { color: '#0891b2', label: 'Location' },
  { color: '#ea580c', label: 'Product' },
];

export function GraphPage() {
  const [companies, setCompanies] = useState<string[]>([]);
  const [selected, setSelected] = useState('');
  const [graph, setGraph] = useState<GraphResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showRelations, setShowRelations] = useState(false);
  const [crossCompany, setCrossCompany] = useState(false);

  useEffect(() => {
    getCompanies()
      .then((res) => {
        const names = (res.companies ?? [])
          .map((c) => c.company)
          .filter(Boolean);
        setCompanies(names);
        if (names.length > 0) setSelected(names[0]);
      })
      .catch((err) =>
        setError(err instanceof Error ? err.message : 'Failed to load companies')
      );
  }, []);

  useEffect(() => {
    if (!selected) return;
    setLoading(true);
    setError(null);
    setGraph(null);
    getGraph(selected, crossCompany ? 'connected' : 'single')
      .then(setGraph)
      .catch((err) =>
        setError(err instanceof Error ? err.message : 'Failed to load graph')
      )
      .finally(() => setLoading(false));
  }, [selected, crossCompany]);

  // deterministic force layout, computed synchronously — no animation
  // loop to babysit, positions are stable for a given payload
  const layout = useMemo(() => {
    if (!graph?.found || !graph.nodes?.length) return null;

    const nodes: LaidOutNode[] = graph.nodes.map((n) => ({ ...n, x: 0, y: 0 }));
    const ids = new Set(nodes.map((n) => n.id));

    const structural = (graph.structural_edges ?? []).filter(
      (e) => ids.has(e.from) && ids.has(e.to)
    );
    const relations = (graph.typed_relations ?? []).filter(
      (r) => ids.has(r.from) && ids.has(r.to)
    );

    const links = structural.map((e) => ({ source: e.from, target: e.to }));

    const sim = forceSimulation(nodes)
      .force(
        'link',
        forceLink(links)
          .id((d) => (d as LaidOutNode).id)
          .distance(85)
      )
      .force('charge', forceManyBody().strength(-160))
      .force('center', forceCenter(W / 2, H / 2))
      .force('collide', forceCollide(24))
      .stop();

    for (let i = 0; i < 300; i++) sim.tick();

    // clamp into the viewBox with a margin
    for (const n of nodes) {
      n.x = Math.max(24, Math.min(W - 24, n.x));
      n.y = Math.max(20, Math.min(H - 20, n.y));
    }

    const pos = new Map(nodes.map((n) => [n.id, n]));
    return { nodes, structural, relations, pos };
  }, [graph]);

  return (
    <div className="page">
      <div className="page-header">
        <h1 className="page-title">Knowledge Graph</h1>
        <p className="page-subtitle">
          Filings and the entities mentioned around them, mapped as a graph.
        </p>
      </div>

      <div className="graph-toolbar">
        <select
          className="form-input form-input--sm graph-toolbar__select"
          value={selected}
          onChange={(e) => setSelected(e.target.value)}
          aria-label="Company"
        >
          {companies.length === 0 && <option value="">No companies yet</option>}
          {companies.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>

        <label className="graph-toolbar__toggle" title="Off: only this company's own subgraph. On: include shared entities and the other companies they connect to.">
          <input
            type="checkbox"
            checked={crossCompany}
            onChange={(e) => setCrossCompany(e.target.checked)}
          />
          show cross-company connections
        </label>

        <label className="graph-toolbar__toggle" title="Relations are pattern-extracted from co-occurring mentions — experimental quality, shown on demand">
          <input
            type="checkbox"
            checked={showRelations}
            onChange={(e) => setShowRelations(e.target.checked)}
          />
          typed relations ({layout?.relations.length ?? 0}) — experimental
        </label>
      </div>

      {loading && <Spinner text="Building graph…" />}
      {error && <Alert variant="error">{error}</Alert>}

      {graph && !graph.found && (
        <Alert variant="info">
          No graph data for <strong>{selected}</strong> yet. Upload a filing first.
        </Alert>
      )}

      {layout && (
        <>
          <div className="graph-legend">
            {LEGEND.map((l) => (
              <span key={l.label} className="graph-legend__chip">
                <span
                  className="graph-legend__dot"
                  style={{ background: l.color }}
                />
                {l.label}
              </span>
            ))}
            <span className="graph-legend__meta">
              {layout.nodes.length} nodes · {layout.structural.length} edges
            </span>
          </div>

          <div className="graph-canvas">
            <svg
              viewBox={`0 0 ${W} ${H}`}
              role="img"
              aria-label={`Entity graph for ${selected}`}
            >
              {layout.structural.map((e, i) => {
                const a = layout.pos.get(e.from)!;
                const b = layout.pos.get(e.to)!;
                return (
                  <line
                    key={`s${i}`}
                    x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                    stroke="currentColor"
                    strokeOpacity={0.14}
                    strokeWidth={1}
                  />
                );
              })}

              {showRelations &&
                layout.relations.map((r, i) => {
                  const a = layout.pos.get(r.from)!;
                  const b = layout.pos.get(r.to)!;
                  return (
                    <g key={`r${i}`}>
                      <line
                        x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                        stroke="#f59e0b"
                        strokeWidth={1.6}
                        strokeDasharray="5 3"
                      />
                      <text
                        x={(a.x + b.x) / 2}
                        y={(a.y + b.y) / 2 - 4}
                        textAnchor="middle"
                        fontSize={8}
                        fill="#f59e0b"
                      >
                        {r.relation}
                      </text>
                    </g>
                  );
                })}

              {layout.nodes.map((n) => (
                <g key={n.id} transform={`translate(${n.x},${n.y})`}>
                  <circle
                    r={nodeRadius(n)}
                    fill={nodeColor(n)}
                    fillOpacity={0.9}
                  >
                    <title>
                      {(n.text || n.id).replace(/\s+/g, ' ')}
                      {n.type === 'entity' ? ` (${n.label ?? 'entity'})` : ` (${n.type})`}
                    </title>
                  </circle>
                  {(n.type !== 'entity' || (n.degree ?? 0) > 1) && (
                    <text
                      y={nodeRadius(n) + 9}
                      textAnchor="middle"
                      fontSize={n.type === 'entity' ? 8.5 : 10.5}
                      fontWeight={n.type === 'entity' ? 400 : 600}
                      fill="currentColor"
                      fillOpacity={0.75}
                    >
                      {displayName(n)}
                    </text>
                  )}
                </g>
              ))}
            </svg>
          </div>
        </>
      )}
    </div>
  );
}
