/**
 * 带「@ 素材提及」的提示词输入框（迁移自旧版 v1.2.0 图像编辑的 @ 弹层）。
 * 输入 @ 唤起素材列表，跟随光标悬浮；↑↓ 选择、Enter/Tab 插入、Esc 关闭；
 * @ 后出现空白或另一个 @ 视为普通文本。插入结果是纯文本标签（如 <Picture 2>），
 * 与 tela 的 --ref 编号一致。默认不高亮首项（旧版 727dab3 的行为），回车仍取第一项。
 */
import { type CSSProperties, type KeyboardEvent, type Ref, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import { mediaUrl } from "@/api/client";

export interface MentionItem {
  /** 插入的标签，如 <Picture 1> */
  tag: string;
  /** 弹层里显示的短名，如 图片1 / 视频2 */
  label: string;
  /** 用来搜索的附加文字（原文件名等） */
  name?: string;
  /** 缩略图（图片才有） */
  thumb?: string;
  kind?: "image" | "video" | "audio";
}

export interface MentionTextareaHandle {
  /** 在光标处插入标签（点缩略图时用），自动补空格 */
  insert: (tag: string) => void;
  focus: () => void;
}

interface Props {
  value: string;
  onChange: (v: string) => void;
  items: MentionItem[];
  placeholder?: string;
  className?: string;
  style?: CSSProperties;
  handleRef?: Ref<MentionTextareaHandle>;
}

/** 找到光标前最近的 @，且 @ 与光标之间没有空白 / 另一个 @，返回 @ 的位置与查询词 */
export function findMention(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret);
  const at = before.lastIndexOf("@");
  if (at < 0) return null;
  const frag = before.slice(at + 1);
  if (/[\s@]/.test(frag)) return null;
  return { start: at, query: frag };
}

/** 把 [start, caret) 这段（@+查询词）换成标签，两侧按需补空格；返回新文本和新光标位置 */
export function applyMention(text: string, start: number, caret: number, tag: string): { text: string; caret: number } {
  const before = text.slice(0, start);
  const after = text.slice(caret);
  const padL = before && !/\s$/.test(before) ? " " : "";
  const padR = after && !/^\s/.test(after) ? " " : after ? "" : " ";
  const out = before + padL + tag + padR + after;
  return { text: out, caret: before.length + padL.length + tag.length + padR.length };
}

export function filterMentions(items: MentionItem[], query: string): MentionItem[] {
  const q = query.trim().toLowerCase();
  if (!q) return items;
  return items.filter(
    (it) =>
      it.label.toLowerCase().includes(q) ||
      it.tag.toLowerCase().includes(q) ||
      (it.name ?? "").toLowerCase().includes(q),
  );
}

/** 用镜像 div 量出 textarea 中某个字符位置的像素坐标（相对 textarea 左上角，已扣滚动） */
function caretCoords(el: HTMLTextAreaElement, pos: number): { left: number; top: number; height: number } {
  const cs = window.getComputedStyle(el);
  const div = document.createElement("div");
  const props = [
    "boxSizing", "width", "paddingTop", "paddingRight", "paddingBottom", "paddingLeft",
    "borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth",
    "fontFamily", "fontSize", "fontWeight", "fontStyle", "letterSpacing", "lineHeight",
    "textTransform", "wordSpacing", "textIndent", "tabSize",
  ] as const;
  for (const p of props) (div.style as unknown as Record<string, string>)[p] = cs[p];
  div.style.position = "absolute";
  div.style.visibility = "hidden";
  div.style.whiteSpace = "pre-wrap";
  div.style.overflowWrap = "break-word";
  div.style.top = "0";
  div.style.left = "-9999px";
  div.textContent = el.value.slice(0, pos);
  const span = document.createElement("span");
  span.textContent = el.value.slice(pos) || ".";
  div.appendChild(span);
  document.body.appendChild(div);
  const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.5;
  const r = { left: span.offsetLeft - el.scrollLeft, top: span.offsetTop - el.scrollTop, height: lh };
  document.body.removeChild(div);
  return r;
}

export function MentionTextarea({ value, onChange, items, placeholder, className, style, handleRef }: Props) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const caretAfter = useRef<number | null>(null);
  const [m, setM] = useState<{ start: number; query: string } | null>(null);
  const [idx, setIdx] = useState(-1);
  const [pos, setPos] = useState<{ left: number; top: number }>({ left: 0, top: 0 });

  const list = m ? filterMentions(items, m.query) : [];

  // 受控组件改值后把光标放回标签后面
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && caretAfter.current != null) {
      el.setSelectionRange(caretAfter.current, caretAfter.current);
      caretAfter.current = null;
    }
  }, [value]);

  // 弹层跟随 @ 的位置；下方放不下就翻到上方
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || !m) return;
    const c = caretCoords(el, m.start);
    const pw = popRef.current?.offsetWidth ?? 200;
    const ph = popRef.current?.offsetHeight ?? 120;
    let left = c.left;
    let top = c.top + c.height + 4;
    if (left + pw > el.clientWidth) left = Math.max(0, el.clientWidth - pw);
    if (top + ph > el.clientHeight && c.top > ph) top = c.top - ph - 4;
    setPos({ left, top });
  }, [m, list.length]);

  function refresh(text: string, caret: number) {
    if (!items.length) {
      setM(null);
      return;
    }
    const found = findMention(text, caret);
    setM(found);
    if (!found) setIdx(-1);
  }

  function pick(it: MentionItem) {
    const el = ref.current;
    if (!el || !m) return;
    const caret = el.selectionStart ?? value.length;
    if (caret < m.start) return setM(null);
    const r = applyMention(value, m.start, caret, it.tag);
    caretAfter.current = r.caret;
    setM(null);
    setIdx(-1);
    onChange(r.text);
  }

  useImperativeHandle(handleRef, () => ({
    insert(tag: string) {
      const el = ref.current;
      const caret = el && document.activeElement === el ? (el.selectionStart ?? value.length) : value.length;
      const r = applyMention(value, caret, caret, tag);
      caretAfter.current = r.caret;
      onChange(r.text);
      el?.focus();
    },
    focus() {
      ref.current?.focus();
    },
  }));

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (!m) return;
    const n = list.length;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (n) setIdx((i) => (i + 1) % n);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (n) setIdx((i) => (i <= 0 ? n - 1 : i - 1));
    } else if (e.key === "Enter" || e.key === "Tab") {
      if (n) {
        e.preventDefault();
        const it = list[idx < 0 ? 0 : idx];
        if (it) pick(it);
      }
    } else if (e.key === "Escape") {
      e.preventDefault();
      setM(null);
    }
  }

  return (
    <div className="mention-wrap">
      <textarea
        ref={ref}
        className={className}
        style={style}
        value={value}
        placeholder={placeholder}
        onChange={(e) => {
          onChange(e.target.value);
          refresh(e.target.value, e.target.selectionStart ?? e.target.value.length);
        }}
        onKeyDown={onKeyDown}
        onKeyUp={(e) => {
          if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
            const t = e.currentTarget;
            refresh(t.value, t.selectionStart ?? t.value.length);
          }
        }}
        onClick={(e) => refresh(e.currentTarget.value, e.currentTarget.selectionStart ?? 0)}
        onBlur={() => setM(null)}
        onScroll={() => m && setM({ ...m })}
      />
      {m && (
        <div ref={popRef} className="mention-popup" style={{ left: pos.left, top: pos.top }} role="listbox">
          {list.length ? (
            list.map((it, i) => (
              <div
                key={it.tag}
                className={`mention-item ${i === idx ? "active" : ""}`}
                role="option"
                aria-selected={i === idx}
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(it);
                }}
                onMouseEnter={() => setIdx(i)}
                title={it.name}
              >
                {it.thumb ? (
                  <img src={mediaUrl(it.thumb)} alt="" />
                ) : (
                  <span className="mention-icon">{it.kind === "video" ? "🎬" : it.kind === "audio" ? "🎵" : "🖼"}</span>
                )}
                <span className="m-tag">{it.label}</span>
              </div>
            ))
          ) : (
            <div className="mention-empty">没有匹配的素材</div>
          )}
        </div>
      )}
    </div>
  );
}

/** 按 tela --ref 顺序生成提及条目：图片 <Picture N>、视频 <Video N>、音频 <Audio N> */
export function mentionItemsFromRefs(refs: { media_type: string; url: string; orig_name?: string }[]): MentionItem[] {
  const n = { image: 0, video: 0, audio: 0 } as Record<string, number>;
  return refs.map((r) => {
    const t = (r.media_type in n ? r.media_type : "image") as "image" | "video" | "audio";
    n[t] = (n[t] ?? 0) + 1;
    const tag = t === "video" ? `<Video ${n[t]}>` : t === "audio" ? `<Audio ${n[t]}>` : `<Picture ${n[t]}>`;
    const label = (t === "video" ? "视频" : t === "audio" ? "音频" : "图片") + n[t];
    return { tag, label, name: r.orig_name, thumb: t === "image" ? r.url : undefined, kind: t };
  });
}
