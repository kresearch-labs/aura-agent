import { fromMarkdown } from "mdast-util-from-markdown";
import { gfm } from "micromark-extension-gfm";
import { gfmFromMarkdown } from "mdast-util-gfm";

export type MdNode = {
  type: string;
  value?: string;
  url?: string;
  alt?: string | null;
  lang?: string | null;
  depth?: number;
  ordered?: boolean;
  start?: number | null;
  checked?: boolean | null;
  align?: (string | null)[];
  position?: { start?: { offset?: number } };
  children?: MdNode[];
};

// links: only these schemes render as links at all
const SAFE_LINK = /^(https?:|mailto:)/i;
// Images: only Aura's own file store; anything remote must never load
const SAFE_IMAGE = /^\/api\/v1\/files\//;

function plainText(node: MdNode): string {
  if (value(node) != null) return value(node) as string;
  return (node.children ?? []).map(plainText).join("");
}
function value(node: MdNode): string | undefined {
  return node.value;
}

function neutraliseNode(node: MdNode, out: MdNode[]): void {
  switch (node.type) {
    case "html":
      // raw markup is shown as the text it is, never interpreted
      out.push({ type: "text", value: node.value ?? "" });
      return;
    case "link": {
      const url = node.url ?? "";
      if (SAFE_LINK.test(url)) out.push(node);
      else out.push({ type: "text", value: plainText(node) });
      return;
    }
    case "image": {
      const url = node.url ?? "";
      if (SAFE_IMAGE.test(url)) out.push(node);
      else if (SAFE_LINK.test(url))
        out.push({
          type: "link",
          url,
          children: [{ type: "text", value: node.alt ? `${node.alt} (${url})` : url }],
        });
      else out.push({ type: "text", value: node.alt ? `${node.alt} (${url})` : url });
      return;
    }
    default: {
      if (node.children) {
        const kids: MdNode[] = [];
        for (const c of node.children) neutraliseNode(c, kids);
        out.push({ ...node, children: kids });
      } else {
        out.push(node);
      }
    }
  }
}

export function parse(src: string): MdNode {
  const tree = fromMarkdown(src, {
    extensions: [gfm()],
    mdastExtensions: [gfmFromMarkdown()],
  }) as unknown as MdNode;
  const out: MdNode[] = [];
  for (const c of tree.children ?? []) neutraliseNode(c, out);
  return { type: "root", children: out };
}
