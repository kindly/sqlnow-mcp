export type TableRow = Record<string, string>;

export type TablePayload = {
  query_id?: string;
  sql?: string;
  columns?: string[];
  types?: string[];
  rows?: TableRow[];
  title?: string;
  offset?: number;
  row_cap?: number;
  total_rows?: number;
  has_more?: boolean;
  loading?: boolean;
  complete?: boolean;
  capped?: boolean;
};
