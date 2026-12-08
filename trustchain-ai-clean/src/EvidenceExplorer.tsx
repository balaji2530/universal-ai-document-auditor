import { useEffect, useMemo, useState } from "react";
import { Background, BackgroundVariant, Controls, MiniMap, ReactFlow } from "@xyflow/react";
import type { Edge, Node, NodeProps } from "@xyflow/react";
import { ArrowRight, Network, Plus } from "lucide-react";
import { Link } from "react-router-dom";
import { getEvidenceGraph, getInvestigations } from "./api";
import type { EvidenceGraph, Investigation } from "./api";

type TrustFlowData = { label: string; kind: string; status: string | null };
type TrustFlowNode = Node<TrustFlowData, "trustChain">;

function TrustGraphNode({ data }: NodeProps<TrustFlowNode>) {
  return <div className={`flow-trust-node flow-node-${data.kind}`}><span>{data.kind}</span><strong>{data.label}</strong><small>{data.status ?? "Not assessed"}</small></div>;
}

const nodeTypes = { trustChain: TrustGraphNode };
const lanes = ["investigation", "claim", "evidence", "decision"];

export default function EvidenceExplorer() {
  const [graph, setGraph] = useState<EvidenceGraph | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [investigations, setInvestigations] = useState<Investigation[]>([]);
  const [scope, setScope] = useState("");
  useEffect(() => { getInvestigations().then(setInvestigations).catch(() => setInvestigations([])); }, []);
  useEffect(() => {
    setGraph(null); setSelectedId(null);
    getEvidenceGraph(scope || undefined).then((data) => { setGraph(data); setError(null); }).catch(() => setError("Could not load evidence graph data. Check that the API is available."));
  }, [scope]);

  const nodes = useMemo(() => graph?.nodes.slice(0, 80) ?? [], [graph]);
  const positions = useMemo(() => {
    const result = new Map<string, { x: number; y: number }>();
    lanes.forEach((kind, lane) => nodes.filter((node) => node.kind === kind).forEach((node, index) => result.set(node.id, { x: 120 + lane * 270, y: 64 + index * 104 })));
    return result;
  }, [nodes]);
  const flowNodes: TrustFlowNode[] = nodes.flatMap((node) => {
    const point = positions.get(node.id);
    return point ? [{ id: node.id, type: "trustChain", position: point, data: { label: node.label, kind: node.kind, status: node.status }, style: { width: 205, padding: 0, border: 0, background: "transparent", boxShadow: "none" }, draggable: false }] : [];
  });
  const flowEdges: Edge[] = (graph?.edges ?? []).filter((edge) => positions.has(edge.source) && positions.has(edge.target)).map((edge) => ({ id: edge.id, source: edge.source, target: edge.target, label: edge.relation, style: { stroke: "#59718e", strokeWidth: 1.5 }, labelStyle: { fill: "#879bb4", fontSize: 8 }, labelBgStyle: { fill: "#0b1422" } }));
  const selected = nodes.find((node) => node.id === selectedId);
  const relationships = graph?.edges.filter((edge) => edge.source === selectedId || edge.target === selectedId) ?? [];

  return <section className="workspace-page">
    <div className="workspace-heading"><div><div className="eyebrow"><span className="eyebrow-line" /> EVIDENCE GRAPH</div><h1>Evidence Explorer</h1><p>Explore investigations, claims, sources, and decisions. SUPPORTED BY and CONTRADICTED BY links come from sources the audit actually retrieved; other edges show association only.</p></div><Link className="button button-primary" to="/investigations/new"><Plus size={16} /> New investigation</Link></div>
    {error && <div className="api-alert" role="alert">{error}</div>}
    <div className="graph-layout">
      <article className="panel graph-panel">
        <div className="graph-toolbar"><select className="text-field picker" aria-label="Investigation" value={scope} onChange={(event) => setScope(event.target.value)}><option value="">All investigations</option>{investigations.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select><div className="graph-legend">{lanes.map((kind) => <span key={kind}><i className={`graph-key graph-key-${kind}`} />{kind}</span>)}</div><span>{graph?.nodes.length ?? 0} nodes · {graph?.edges.length ?? 0} associations{(graph?.nodes.length ?? 0) > nodes.length ? " · displaying first 80" : ""}</span></div>
        {nodes.length ? <div className="graph-flow"><ReactFlow nodes={flowNodes} edges={flowEdges} nodeTypes={nodeTypes} onNodeClick={(_, node) => setSelectedId(node.id)} fitView fitViewOptions={{ padding: 0.2 }} nodesDraggable={false} nodesConnectable={false} elementsSelectable panOnDrag zoomOnScroll minZoom={0.2} maxZoom={1.7} aria-label="Interactive evidence graph"><Background variant={BackgroundVariant.Dots} gap={20} size={1} color="#283a53" /><Controls showInteractive={false} /><MiniMap nodeColor={(node) => `var(--graph-${String(node.data.kind)})`} maskColor="rgba(4,10,18,.65)" /></ReactFlow></div> : <div className="graph-empty"><Network size={24} /><strong>{graph ? "No graph records yet" : error ? "Graph unavailable" : "Loading graph"}</strong><span>Add claims and evidence to an investigation to build the graph.</span><Link className="button button-secondary" to="/investigations/new">Start an investigation</Link></div>}
      </article>
      <aside className="panel graph-detail"><div className="panel-kicker">NODE DETAILS</div><h2>{selected?.kind ?? "Select a node"}</h2>{selected ? <><strong>{selected.label}</strong><p>Status: {selected.status ?? "Not assessed"}</p><Link to={`/investigations/${selected.investigationId}`}>Open investigation <ArrowRight size={14} /></Link><div className="graph-relationships"><strong>Recorded relationships</strong>{relationships.length ? relationships.map((edge) => <span key={edge.id}>{edge.relation.replaceAll("_", " ")}</span>) : <span>No linked records</span>}</div></> : <p>Choose a node to inspect its recorded label, status, and relationships.</p>}<div className="graph-note">Only SUPPORTED BY / CONTRADICTED BY links reflect an audit finding. ASSOCIATED WITH links are grouping only.</div></aside>
    </div>
  </section>;
}
