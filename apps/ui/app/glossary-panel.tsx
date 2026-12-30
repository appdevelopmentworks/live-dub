"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import {
  type Term, type TermChange, deleteTerm, exportGlossary, fetchGlossary, importGlossary, putTerm, reason,
} from "../lib/engine";

const BLANK: Term = { en: "", ja: "", note: "" };

/** 1語分の欄。直すと「保存」が押せるようになる。term がなければ、足す欄。 */
function TermRow({ term, onSave, onDelete }: {
  term?: Term; onSave: (change: TermChange) => Promise<boolean>; onDelete?: () => void;
}) {
  const [draft, setDraft] = useState(term ?? BLANK);
  const before = term ?? BLANK;
  const dirty = draft.en !== before.en || draft.ja !== before.ja || draft.note !== before.note;
  const name = term ? `${term.en} の` : "足す語の";
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (await onSave({ ...draft, instead_of: term?.en ?? "" }) && !term) setDraft(BLANK);
  };
  return (
    <form className="term" onSubmit={(e) => void submit(e)}>
      <input lang="en" aria-label={`${name}英語`} placeholder="英語" value={draft.en} spellCheck={false} onChange={(e) => setDraft({ ...draft, en: e.target.value })} />
      <input aria-label={`${name}訳`} placeholder="訳" value={draft.ja} onChange={(e) => setDraft({ ...draft, ja: e.target.value })} />
      <input aria-label={`${name}メモ`} placeholder="メモ（なくてもよい）" value={draft.note} onChange={(e) => setDraft({ ...draft, note: e.target.value })} />
      <button type="submit" disabled={!dirty || !draft.en.trim() || !draft.ja.trim()}>{term ? "保存" : "足す"}</button>
      {onDelete && <button type="button" aria-label={`${name}行を消す`} onClick={onDelete}>消す</button>}
    </form>
  );
}

export function GlossaryPanel({ port }: { port: number }) {
  const [terms, setTerms] = useState<Term[] | null>(null);
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  const picker = useRef<HTMLInputElement>(null);

  const run = async (action: () => Promise<Term[] | string>): Promise<boolean> => {
    setMessage("");
    setFailure("");
    try {
      const got = await action();
      if (typeof got === "string") setMessage(got);
      else setTerms(got);
      return true;
    } catch (e) {
      setFailure(reason(e));
      return false;
    }
  };
  useEffect(() => {
    void run(() => fetchGlossary(port));
  }, [port]);
  const read = async (file: File) => {
    const r = await importGlossary(port, file);
    setTerms(await fetchGlossary(port));
    return `読み込みました（足した語 ${r.added}、書き換えた語 ${r.changed}${r.skipped ? `、英語か訳がなくて飛ばした行 ${r.skipped}` : ""}）`;
  };

  return (
    <section>
      <h2 id="glossary">用語集</h2>
      <p className="detail">文字起こしのヒントと、訳の決まりに使います。変えると、次に「開始」を押したときから使います。聞き違いを直すときは、音の似た語を両方入れてください（「Claude」だけを入れると、「cloud」まで「Claude」と聞き取ることがあります）。</p>
      {failure && <p className="status fail" role="alert">{failure}</p>}
      <div className="terms">
        <TermRow onSave={(t) => run(() => putTerm(port, t))} />
        {terms?.map((t) => (
          <TermRow key={`${t.en}|${t.ja}|${t.note}`} term={t} onSave={(c) => run(() => putTerm(port, c))}
            onDelete={() => void run(() => deleteTerm(port, t.en))} />
        ))}
      </div>
      <div className="row">
        <input ref={picker} type="file" accept=".csv,text/csv" hidden onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = ""; // 同じファイルをもう一度選べるように
          if (file) void run(() => read(file));
        }} />
        <button type="button" onClick={() => picker.current?.click()}>CSV を読み込む…</button>
        <button type="button" disabled={!terms?.length} onClick={() => void run(async () => `書き出しました：${(await exportGlossary(port)).path}`)}>CSV に書き出す</button>
      </div>
      {message && <p className="path" role="status">{message}</p>}
    </section>
  );
}
