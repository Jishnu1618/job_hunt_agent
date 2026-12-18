import { useState, type FormEvent } from "react";
import type {
  SourceAccessMode,
  SourceAccessStatus,
  SourceConfigItem,
  SourceKind,
  SourcesResponse,
} from "../types";

interface SourcesViewProps {
  data: SourcesResponse | null;
  onSaveSource: (source: SourceConfigItem) => Promise<void>;
  onPatchSource: (
    sourceId: string,
    patch: Partial<Pick<SourceConfigItem, "enabled" | "access_status" | "priority">>,
  ) => Promise<void>;
  busy: boolean;
}

export function SourcesView({ data, onSaveSource, onPatchSource, busy }: SourcesViewProps) {
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState<SourceKind>("aggregator");
  const [priority, setPriority] = useState(2);
  const [startUrl, setStartUrl] = useState("");
  const [allowedHosts, setAllowedHosts] = useState("");
  const [accessMode, setAccessMode] = useState<SourceAccessMode>("browser");
  const [accessStatus, setAccessStatus] = useState<SourceAccessStatus>("approved");
  const [enabled, setEnabled] = useState(true);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const hosts = allowedHosts
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    await onSaveSource({
      id: id.trim(),
      name: name.trim(),
      kind,
      priority: Number(priority),
      start_url: startUrl.trim() || null,
      allowed_hosts: hosts,
      access_mode: accessMode,
      access_status: accessStatus,
      enabled,
    });
    setId("");
    setName("");
    setStartUrl("");
    setAllowedHosts("");
  }

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Discovery Sources ({data?.sources.length ?? 0})
            </h2>
            <p className="text-xs text-slate-500">
              {data?.configured
                ? "Loaded from config/sources.yaml"
                : "Showing template defaults — save a source below to write config/sources.yaml"}
            </p>
          </div>
          {data?.limits && (
            <div className="text-xs text-slate-600">
              Budgets: {data.limits.total_run_seconds}s max • {data.limits.total_llm_calls} LLM calls
              • {data.limits.per_source_actions} actions/source
            </div>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2 pr-3">ID</th>
                <th className="py-2 pr-3">Name / URL</th>
                <th className="py-2 pr-3">Kind / Priority</th>
                <th className="py-2 pr-3">Approval</th>
                <th className="py-2 pr-3">Enabled</th>
                <th className="py-2">Last Run</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.sources ?? []).map((src) => {
                const last = data?.latest_runs[src.id];
                return (
                  <tr key={src.id}>
                    <td className="py-2 pr-3 font-mono font-medium text-slate-900">{src.id}</td>
                    <td className="py-2 pr-3">
                      <div className="font-medium text-slate-900">{src.name}</div>
                      <div className="text-slate-500">{src.start_url ?? "(manual intake)"}</div>
                    </td>
                    <td className="py-2 pr-3">
                      {src.kind} • P{src.priority} ({src.access_mode})
                    </td>
                    <td className="py-2 pr-3">
                      <select
                        disabled={busy}
                        value={src.access_status}
                        onChange={(e) =>
                          void onPatchSource(src.id, {
                            access_status: e.target.value as SourceAccessStatus,
                          })
                        }
                        className="rounded border border-slate-300 px-1.5 py-0.5 text-xs"
                      >
                        <option value="pending_review">pending_review</option>
                        <option value="approved">approved</option>
                        <option value="restricted">restricted</option>
                      </select>
                    </td>
                    <td className="py-2 pr-3">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void onPatchSource(src.id, { enabled: !src.enabled })}
                        className={`rounded px-2 py-0.5 font-medium ${
                          src.enabled
                            ? "bg-emerald-100 text-emerald-800"
                            : "bg-slate-100 text-slate-700"
                        }`}
                      >
                        {src.enabled ? "Enabled" : "Disabled"}
                      </button>
                    </td>
                    <td className="py-2 text-slate-600">
                      {last
                        ? `${last.status} (+${last.jobs_inserted}) — ${last.stop_reason ?? ""}`
                        : "Never run"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-3 rounded-lg border border-slate-200 bg-white p-4"
      >
        <h2 className="text-sm font-semibold text-slate-900">Add or Update Discovery Source</h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <input
            type="text"
            required
            placeholder="Source ID (e.g. company_acme)"
            value={id}
            onChange={(e) => setId(e.target.value)}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
          />
          <input
            type="text"
            required
            placeholder="Display Name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
          />
          <input
            type="number"
            min={0}
            max={10}
            value={priority}
            onChange={(e) => setPriority(Number(e.target.value))}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
          />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <input
            type="url"
            placeholder="https://careers.example.com/jobs"
            value={startUrl}
            onChange={(e) => setStartUrl(e.target.value)}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
          />
          <input
            type="text"
            placeholder="Allowed hosts (comma-separated, e.g. careers.example.com)"
            value={allowedHosts}
            onChange={(e) => setAllowedHosts(e.target.value)}
            className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
          />
        </div>
        <div className="flex flex-wrap items-center gap-4 text-xs">
          <label className="flex items-center gap-1.5">
            Kind:
            <select
              value={kind}
              onChange={(e) => setKind(e.target.value as SourceKind)}
              className="rounded border border-slate-300 px-2 py-1"
            >
              <option value="company_portal">company_portal (P1)</option>
              <option value="aggregator">aggregator (P2)</option>
              <option value="hiring_post">hiring_post (P3)</option>
              <option value="ats_feed">ats_feed (API)</option>
            </select>
          </label>
          <label className="flex items-center gap-1.5">
            Mode:
            <select
              value={accessMode}
              onChange={(e) => setAccessMode(e.target.value as SourceAccessMode)}
              className="rounded border border-slate-300 px-2 py-1"
            >
              <option value="browser">browser</option>
              <option value="api">api</option>
              <option value="manual_import">manual_import</option>
            </select>
          </label>
          <label className="flex items-center gap-1.5">
            Status:
            <select
              value={accessStatus}
              onChange={(e) => setAccessStatus(e.target.value as SourceAccessStatus)}
              className="rounded border border-slate-300 px-2 py-1"
            >
              <option value="approved">approved</option>
              <option value="pending_review">pending_review</option>
              <option value="restricted">restricted</option>
            </select>
          </label>
          <label className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
            Enabled
          </label>
          <button
            type="submit"
            disabled={busy}
            className="ml-auto rounded-md bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            Save Source
          </button>
        </div>
      </form>
    </div>
  );
}
