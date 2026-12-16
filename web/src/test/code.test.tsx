import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DiffBlock, SqlBlock } from "../components/Code";

describe("SQL e diff coloridos", () => {
  it("marca palavra-chave, tipo, texto, número, comentário e comando que apaga, com o SQL identado", () => {
    const sql = "-- r8\nALTER TABLE public.t ADD COLUMN c varchar(20) DEFAULT 'a b';\nDROP INDEX idx_t;";
    const { container } = render(<SqlBlock sql={sql} />);
    const pre = container.querySelector("pre")!;
    expect(pre.textContent).toBe("-- r8\nALTER TABLE public.t\n  ADD COLUMN c varchar(20) DEFAULT 'a b';\n\nDROP INDEX idx_t;");
    const of = (cls: string) => [...pre.querySelectorAll(`.${cls}`)].map((e) => e.textContent);
    expect(of("tok-com")).toEqual(["-- r8"]);
    expect(of("tok-kw")).toEqual(["ALTER", "TABLE", "ADD", "COLUMN", "DEFAULT", "INDEX"]);
    expect(of("tok-type")).toEqual(["varchar"]);
    expect(of("tok-num")).toEqual(["20"]);
    expect(of("tok-str")).toEqual(["'a b'"]);
    expect(of("tok-danger")).toEqual(["DROP"]);
  });

  it("diff: linhas com + e - ganham classe", () => {
    const { container } = render(<DiffBlock diff={"  id int\n+ email varchar\n- name text"} />);
    expect(container.querySelector(".line.add")).toHaveTextContent("+ email varchar");
    expect(container.querySelector(".line.del")).toHaveTextContent("- name text");
    expect(container.querySelector("pre")!.textContent).toBe("  id int\n+ email varchar\n- name text\n");
  });
});
