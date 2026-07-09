import { useState, useRef, useEffect } from 'react';
import { Send, ShieldCheck, ShieldAlert, Zap, FileText } from 'lucide-react';
import { queryFiling } from '../api/client';
import type { QueryResponse, Confidence, Verification, Citation, TokenStats } from '../types/api';
import { ConfidenceBadge } from '../components/ui/ConfidenceBadge';
import { Alert } from '../components/ui/Alert';

function VerificationBadge({ verification }: { verification: Verification }) {
  if (verification.checked === 0) return null;
  return verification.all_verified ? (
    <span
      className="confidence-badge confidence-badge--high confidence-badge--sm"
      title={verification.note}
    >
      <ShieldCheck size={12} /> {verification.checked}/{verification.checked} numbers verified
    </span>
  ) : (
    <span
      className="confidence-badge confidence-badge--low confidence-badge--sm"
      title={verification.note}
    >
      <ShieldAlert size={12} /> {verification.unverified.length} unverified number
      {verification.unverified.length > 1 ? 's' : ''}:{' '}
      {verification.unverified.map((u) => u.raw).join(', ')}
    </span>
  );
}

function TokenBadge({ stats }: { stats: TokenStats }) {
  if (stats.saved_pct === null || stats.saved_pct === undefined) return null;
  return (
    <span
      className="confidence-badge confidence-badge--high confidence-badge--sm"
      title={`~${stats.prompt_tokens.toLocaleString()} vs ~${stats.baseline_tokens.toLocaleString()} prompt tokens (${stats.note})`}
    >
      <Zap size={12} /> ~{stats.saved_pct}% fewer tokens
    </span>
  );
}

function CitationsLine({ citations }: { citations: Citation[] }) {
  const pages = citations
    .filter((c) => c.page)
    .map((c) => `p.${c.page}`);
  if (pages.length === 0) return null;
  const label = citations[0]?.company
    ? `${citations[0].company} ${citations[0].year ?? ''} filing, ${pages.join(', ')}`
    : pages.join(', ');
  return (
    <span
      className="confidence-badge confidence-badge--sm"
      title="Source pages used for this answer"
    >
      <FileText size={12} /> {label}
    </span>
  );
}

interface Message {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  response?: QueryResponse;
  error?: string;
}

let msgId = 0;

function renderAnswerWithHighlights(
  answer: string,
  flaggedValues?: Record<string, { value: string | number; confidence: Confidence }>
): React.ReactNode {
  if (!flaggedValues || Object.keys(flaggedValues).length === 0) return <p>{answer}</p>;

  // highlight flagged values inline
  let result = answer;
  const segments: React.ReactNode[] = [];

  Object.entries(flaggedValues).forEach(([key, { value, confidence }]) => {
    const str = String(value);
    const idx = result.indexOf(str);
    if (idx !== -1) {
      if (idx > 0) segments.push(result.slice(0, idx));
      segments.push(
        <span key={key} className={`flagged-value flagged-value--${confidence}`}>
          {str}
          <ConfidenceBadge confidence={confidence} size="sm" />
        </span>
      );
      result = result.slice(idx + str.length);
    }
  });
  segments.push(result);

  return <p>{segments}</p>;
}

export function AskPage() {
  const [company, setCompany] = useState('');
  const [year, setYear] = useState('');
  const [question, setQuestion] = useState('');
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    if (!question.trim() || !company.trim() || !year.trim() || loading) return;

    const userMsg: Message = {
      id: ++msgId,
      role: 'user',
      text: question.trim(),
    };

    setMessages((prev) => [...prev, userMsg]);
    setQuestion('');
    setLoading(true);

    try {
      const res = await queryFiling({
        company: company.trim(),
        year: year.trim(),
        question: userMsg.text,
      });

      setMessages((prev) => [
        ...prev,
        {
          id: ++msgId,
          role: 'assistant',
          text: res.answer,
          response: res,
          error: res.error,
        },
      ]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: ++msgId,
          role: 'assistant',
          text: '',
          error: err instanceof Error ? err.message : 'Request failed',
        },
      ]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="page page--chat">
      <div className="page-header">
        <h1 className="page-title">Ask a Question</h1>
        <p className="page-subtitle">Query the filing using natural language.</p>
      </div>

      {/* Context bar */}
      <div className="chat-context">
        <input
          type="text"
          className="form-input"
          placeholder="Company name"
          value={company}
          onChange={(e) => setCompany(e.target.value)}
        />
        <input
          type="text"
          className="form-input form-input--sm"
          placeholder="Fiscal year"
          value={year}
          onChange={(e) => setYear(e.target.value)}
        />
      </div>

      {/* Message list */}
      <div className="chat-messages">
        {messages.length === 0 && (
          <div className="chat-empty">
            <p>Enter a company and year above, then ask anything about their filing.</p>
            <ul className="chat-suggestions">
              <li>"What was the revenue growth year over year?"</li>
              <li>"Are there any going-concern risks?"</li>
              <li>"What is the debt-to-equity ratio?"</li>
            </ul>
          </div>
        )}

        {messages.map((msg) => (
          <div key={msg.id} className={`chat-bubble chat-bubble--${msg.role}`}>
            <span className="chat-bubble__role">
              {msg.role === 'user' ? 'You' : 'FinSight'}
            </span>
            {msg.error ? (
              <Alert variant="error">{msg.error}</Alert>
            ) : msg.role === 'assistant' && msg.response ? (
              <>
                <div className="chat-bubble__body">
                  {renderAnswerWithHighlights(msg.text, msg.response.flagged_values)}
                </div>
                <div className="chat-bubble__meta">
                  {msg.response.confidence && (
                    <ConfidenceBadge confidence={msg.response.confidence} />
                  )}
                  {msg.response.source === 'direct_lookup' && (
                    <span
                      className="confidence-badge confidence-badge--high confidence-badge--sm"
                      title="Answered from extracted metrics — no LLM tokens used"
                    >
                      <Zap size={12} /> direct lookup, 0 LLM tokens
                    </span>
                  )}
                  {msg.response.source !== 'direct_lookup' && msg.response.token_stats && (
                    <TokenBadge stats={msg.response.token_stats} />
                  )}
                  {msg.response.verification && (
                    <VerificationBadge verification={msg.response.verification} />
                  )}
                  {msg.response.citations && (
                    <CitationsLine citations={msg.response.citations} />
                  )}
                </div>
              </>
            ) : (
              <p className="chat-bubble__body">{msg.text}</p>
            )}
          </div>
        ))}

        {loading && (
          <div className="chat-bubble chat-bubble--assistant">
            <span className="chat-bubble__role">FinSight</span>
            <span className="chat-typing">
              <span /><span /><span />
            </span>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Input */}
      <form onSubmit={handleSend} className="chat-input-row">
        <input
          type="text"
          className="form-input chat-input"
          placeholder="Ask a question about this filing…"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          disabled={loading || !company || !year}
        />
        <button
          type="submit"
          className="btn btn--icon"
          disabled={loading || !question.trim() || !company || !year}
          aria-label="Send"
        >
          <Send size={18} />
        </button>
      </form>
    </div>
  );
}
