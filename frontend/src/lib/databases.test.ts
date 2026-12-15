import { describe, expect, it } from "vitest";
import { defaultPort, describeRel, relationsOf, selectAll, splitKey, tableKey } from "./databases";

const rels = [{ from_schema: "public", from_table: "orders", from_columns: ["customer_id"], to_schema: "public", to_table: "customers", to_columns: ["id"] }];

describe("database helpers", () => {
  it("quotes identifiers per dialect, doubling embedded quotes", () => {
    expect(selectAll("postgresql", "public", "My Table")).toBe('SELECT * FROM "public"."My Table" LIMIT 100');
    expect(selectAll("mysql", "shop", "or`ders")).toBe("SELECT * FROM `shop`.`or``ders` LIMIT 100");
    expect(selectAll("mssql", "dbo", "a]b", 5)).toBe("SELECT TOP 5 * FROM [dbo].[a]]b]");
    expect(selectAll("sqlite", "main", "t")).toBe('SELECT * FROM "t" LIMIT 100');
  });
  it("finds relationships in both directions", () => {
    expect(relationsOf(rels, "public", "orders").references).toHaveLength(1);
    expect(relationsOf(rels, "public", "customers").referencedBy).toHaveLength(1);
    expect(relationsOf(rels, "public", "customers").references).toHaveLength(0);
    expect(describeRel(rels[0])).toBe("orders.customer_id → customers.id");
  });
  it("round-trips table keys and knows default ports", () => {
    expect(splitKey(tableKey("public", "orders"))).toEqual({ schema: "public", table: "orders" });
    expect([defaultPort("postgresql"), defaultPort("mysql"), defaultPort("mssql"), defaultPort("sqlite")]).toEqual([5432, 3306, 1433, null]);
  });
});
