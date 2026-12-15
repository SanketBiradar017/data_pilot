export type Dialect = "postgresql" | "mysql" | "mssql" | "sqlite";
export interface DbConnection { id: number; name: string; dialect: Dialect; label: string; host: string; port: number | null; database: string; username: string; ssl_mode: string; status: "unknown" | "ok" | "error"; last_error: string; last_checked_at: string | null; server_version: string; created_at: string; has_password: boolean }
export interface DbList { connections: DbConnection[]; dialects: { id: Dialect; label: string; port: number | null }[]; policy: { allow_private_hosts: boolean; query_timeout: number; query_max_rows: number; import_max_rows: number } }
export interface DbColumn { name: string; type: string; nullable: boolean; pk: boolean }
export interface DbTable { name: string; kind: "table" | "view"; columns: DbColumn[] }
export interface DbRelationship { from_schema: string; from_table: string; from_columns: string[]; to_schema: string; to_table: string; to_columns: string[] }
export interface DbSchema { dialect: Dialect; schemas: { name: string; tables: DbTable[] }[]; relationships: DbRelationship[]; truncated: boolean; table_count: number; cached_at: string | null }
export interface QueryResult { sql: string; columns: string[]; rows: unknown[][]; truncated: boolean; elapsed_ms: number; row_count: number; max_rows: number }
export interface QueryLogItem { id: number; kind: string; sql: string; status: "ok" | "error"; rows: number | null; duration_ms: number; error: string; created_at: string }

export const SSL_MODES = [{ v: "prefer", l: "Prefer (use TLS when available)" }, { v: "require", l: "Require (encrypted)" }, { v: "verify-full", l: "Verify certificate" }, { v: "disable", l: "Disable" }];

export const tableKey = (schema: string, table: string) => `${schema}\u0000${table}`;
export const splitKey = (k: string) => { const [schema, table] = k.split("\u0000"); return { schema, table }; };

/** Tables a given table points to / is pointed to by (for the relationship list). */
export function relationsOf(rels: DbRelationship[], schema: string, table: string) {
  const same = (s: string, a: string) => (a === s || (!a && !s) || s === "main");
  return {
    references: rels.filter((r) => r.from_table === table && same(schema, r.from_schema)),
    referencedBy: rels.filter((r) => r.to_table === table && same(schema, r.to_schema)),
  };
}

export const describeRel = (r: DbRelationship) => `${r.from_table}.${r.from_columns.join(", ")} → ${r.to_table}.${r.to_columns.join(", ")}`;

/** SELECT * for a table, quoted for the dialect, as a starting point in the query editor. */
export function selectAll(dialect: Dialect, schema: string, table: string, limit = 100): string {
  const q = (n: string) => (dialect === "mysql" ? `\`${n.replace(/`/g, "``")}\`` : dialect === "mssql" ? `[${n.replace(/]/g, "]]")}]` : `"${n.replace(/"/g, '""')}"`);
  const name = schema && schema !== "main" ? `${q(schema)}.${q(table)}` : q(table);
  return dialect === "mssql" ? `SELECT TOP ${limit} * FROM ${name}` : `SELECT * FROM ${name} LIMIT ${limit}`;
}

export function defaultPort(d: Dialect): number | null { return d === "postgresql" ? 5432 : d === "mysql" ? 3306 : d === "mssql" ? 1433 : null; }
export const statusTone = (s: string): "green" | "red" | "slate" => (s === "ok" ? "green" : s === "error" ? "red" : "slate");
