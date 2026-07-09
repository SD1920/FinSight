// ─── Shared ──────────────────────────────────────────────────────────────────

export type Confidence = 'high' | 'medium' | 'low';
export type Recommendation = 'BUY' | 'HOLD' | 'AVOID' | 'SKIP';

// ─── Metric formats ───────────────────────────────────────────────────────────

export interface MetricObject {
  value: number | string | null;
  confidence: Confidence;
  currency?: string | null;
  alternatives?: unknown[];
  needs_clarification?: boolean;
  validator_note?: string;
}

// A metric field may be a rich object OR a plain number (for ratios etc.)
export type MetricValue = MetricObject | number | null;

// ─── Upload ───────────────────────────────────────────────────────────────────

export interface UploadResponse {
  success: boolean;
  company: string;
  year: number | string;
  message?: string;
  low_confidence_metrics?: string[];
  error?: string;
}

// ─── Report ───────────────────────────────────────────────────────────────────

export interface ReportMetrics {
  [key: string]: MetricValue;
}

export interface Report {
  company: string;
  year: number | string;
  metrics: ReportMetrics;
  narrative?: string;
  error?: string;
}

// ─── Red Flags ────────────────────────────────────────────────────────────────

export type Severity = 'high' | 'medium' | 'low' | 'critical';

export interface RedFlag {
  flag: string;
  severity: Severity;
  confidence?: Confidence;
  detail?: string;
}

export interface RedFlagsResponse {
  company: string;
  year: number | string;
  red_flags: RedFlag[];
  error?: string;
}

// ─── Recommendation ───────────────────────────────────────────────────────────

export interface RecommendationResponse {
  company: string;
  year: number | string;
  recommendation: Recommendation;
  triggers: string[];
  confidence?: Confidence;
  reasoning?: string;
  error?: string;
}

// ─── Query ────────────────────────────────────────────────────────────────────

export interface QueryRequest {
  company: string;
  year: number | string;
  question: string;
}

export interface Citation {
  company: string | null;
  year: string | number | null;
  page: number | null;
}

export interface UnverifiedNumber {
  raw: string;
  value: number;
  unit: string | null;
}

export interface Verification {
  all_verified: boolean;
  checked: number;
  unverified: UnverifiedNumber[];
  note: string;
}

export interface TokenStats {
  prompt_tokens: number;
  baseline_tokens: number;
  saved_pct: number | null;
  note: string;
}

export interface QueryResponse {
  answer: string;
  latency?: number;
  chunks_used?: number;
  source?: 'direct_lookup' | 'llm_unavailable';
  citations?: Citation[];
  verification?: Verification;
  token_stats?: TokenStats;
  confidence?: Confidence;
  sources?: string[];
  flagged_values?: Record<string, { value: string | number; confidence: Confidence }>;
  error?: string;
}

// ─── Compare ─────────────────────────────────────────────────────────────────

export interface CompareEntry {
  company: string;
  year: number | string;
}

export interface CompareRequest {
  entries: CompareEntry[];
}

export interface CompareResponse {
  comparison: Record<string, Record<string, MetricValue>>;
  companies: CompareEntry[];
  error?: string;
}

// ─── Graph ────────────────────────────────────────────────────────────────────

export interface GraphNode {
  id: string;
  type: 'company' | 'filing' | 'entity';
  label?: string; // spaCy label for entities: ORG / PERSON / GPE / ...
  text?: string;  // original mention text for entities
  company?: string;
  year?: string | number;
  sector?: string;
  degree?: number;
}

export interface GraphEdge {
  from: string;
  to: string;
  rel?: string;
}

export interface TypedRelation {
  from: string;
  to: string;
  relation: string;
  source?: string | null;
  confidence?: string | null;
}

export interface GraphResponse {
  company: string;
  found: boolean;
  node_count?: number;
  nodes?: GraphNode[];
  structural_edges?: GraphEdge[];
  typed_relations?: TypedRelation[];
}

// ─── Companies ────────────────────────────────────────────────────────────────

export interface CompanyEntry {
  company: string;
  years: (number | string)[];
}

export interface CompaniesResponse {
  companies: CompanyEntry[];
  error?: string;
}
