import { describe, expect, test } from "bun:test";
import { decodeHtmlEntities, htmlToParagraphs, htmlToText } from "../src/helpers";

describe("HTML entity decoding", () => {
  test("decodes each entity once, so an escaped tag stays text", () => {
    expect(decodeHtmlEntities("&amp;lt;script&amp;gt;")).toBe("&lt;script&gt;");
    expect(htmlToText("<p>&amp;lt;b&amp;gt;bold&amp;lt;/b&amp;gt;</p>")).toBe("&lt;b&gt;bold&lt;/b&gt;");
    expect(htmlToParagraphs("<p>&amp;#60;img src=x&amp;#62;</p>")).toBe("&#60;img src=x&#62;");
  });

  test("text escaped in the source is content, not markup", () => {
    expect(htmlToText("<p>Use &lt;div&gt; and &lt;/div&gt;</p>")).toBe("Use <div> and </div>");
  });

  test("decodes named, decimal and hex references", () => {
    expect(decodeHtmlEntities("Caf&eacute; &mdash; &#233; &#xE9; &#x1F600; &nbsp;&hellip;")).toBe(
      "Caf&eacute; — é é \u{1F600}  …".replace(" ", " "),
    );
  });

  test("leaves unknown names and out-of-range code points as written", () => {
    expect(decodeHtmlEntities("&bogus; &#x110000; &constructor; &toString;")).toBe(
      "&bogus; &#x110000; &constructor; &toString;",
    );
  });
});
