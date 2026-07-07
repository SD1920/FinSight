import { useState, useRef } from 'react';
import { UploadCloud, FileText } from 'lucide-react';
import { uploadFiling } from '../api/client';
import type { UploadResponse } from '../types/api';
import { Alert } from '../components/ui/Alert';
import { Spinner } from '../components/ui/Spinner';

export function UploadPage() {
  const [file, setFile] = useState<File | null>(null);
  const [company, setCompany] = useState('');
  const [year, setYear] = useState('');
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<UploadResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);

  function handleFile(f: File) {
    setFile(f);
    setResult(null);
    setError(null);
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragOver(false);
    const f = e.dataTransfer.files[0];
    if (f) handleFile(f);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!file || !company.trim() || !year.trim()) return;

    setLoading(true);
    setError(null);
    setResult(null);

    try {
      const res = await uploadFiling(file, company.trim(), year.trim());
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setLoading(false);
    }
  }

  const canSubmit = file && company.trim() && year.trim() && !loading;

  return (
    <div className="page">
      <div className="page-header">
        <h1 className="page-title">Upload Filing</h1>
        <p className="page-subtitle">
          Upload an annual report PDF to extract financial metrics and generate analysis.
        </p>
      </div>

      <form onSubmit={handleSubmit} className="upload-form">
        {/* Drop zone */}
        <div
          className={`dropzone ${dragOver ? 'dropzone--active' : ''} ${file ? 'dropzone--filled' : ''}`}
          onClick={() => fileInputRef.current?.click()}
          onDrop={onDrop}
          onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
          onDragLeave={() => setDragOver(false)}
          role="button"
          tabIndex={0}
          aria-label="Click or drag to upload a filing PDF"
          onKeyDown={(e) => e.key === 'Enter' && fileInputRef.current?.click()}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf"
            className="sr-only"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) handleFile(f);
            }}
          />
          {file ? (
            <>
              <FileText size={32} className="dropzone__icon dropzone__icon--file" />
              <p className="dropzone__filename">{file.name}</p>
              <p className="dropzone__size">{(file.size / 1024 / 1024).toFixed(2)} MB · Click to change</p>
            </>
          ) : (
            <>
              <UploadCloud size={32} className="dropzone__icon" />
              <p className="dropzone__primary">Drop your annual report here</p>
              <p className="dropzone__secondary">PDF files only · Click to browse</p>
            </>
          )}
        </div>

        {/* Fields */}
        <div className="form-row">
          <div className="form-field">
            <label className="form-label" htmlFor="company">Company name</label>
            <input
              id="company"
              type="text"
              className="form-input"
              placeholder="e.g. Apple Inc"
              value={company}
              onChange={(e) => setCompany(e.target.value)}
              required
            />
          </div>
          <div className="form-field form-field--sm">
            <label className="form-label" htmlFor="year">Fiscal year</label>
            <input
              id="year"
              type="text"
              className="form-input"
              placeholder="e.g. 2023"
              value={year}
              onChange={(e) => setYear(e.target.value)}
              required
            />
          </div>
        </div>

        <button
          type="submit"
          className="btn btn--primary"
          disabled={!canSubmit}
        >
          {loading ? 'Uploading…' : 'Upload and analyse'}
        </button>
      </form>

      {loading && <Spinner text="Uploading and processing filing…" />}

      {error && (
        <Alert variant="error" title="Upload failed">
          {error}
        </Alert>
      )}

      {result && (
        <div className="upload-result">
          {result.error ? (
            <Alert variant="warning" title="Processing note">
              {result.error}
            </Alert>
          ) : (
            <Alert variant="success" title="Filing processed">
              {result.message || `${result.company} (${result.year}) is ready for analysis.`}
            </Alert>
          )}

          {result.low_confidence_metrics && result.low_confidence_metrics.length > 0 && (
            <div className="low-confidence-panel">
              <h3 className="low-confidence-panel__title">
                ⚠ Low-confidence metrics detected
              </h3>
              <p className="low-confidence-panel__desc">
                The following metrics could not be extracted with high confidence. Review them before making decisions.
              </p>
              <ul className="low-confidence-list">
                {result.low_confidence_metrics.map((m) => (
                  <li key={m} className="low-confidence-list__item">{m}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
