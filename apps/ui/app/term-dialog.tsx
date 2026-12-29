"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { putTerm, reason } from "../lib/engine";

/** 字幕の文を右クリックしたときに出す。sentence は、その文の英語と訳。 */
export function TermDialog({ port, word, sentence, onClose }: {
  port: number; word: string; sentence: { en: string; ja: string }; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [en, setEn] = useState(word);
  const [ja, setJa] = useState("");
  const [failure, setFailure] = useState("");
  useEffect(() => {
    dialog.current?.showModal(); // 開くと最初の欄に移るので、そのあとで動かす
    dialog.current?.querySelectorAll("input")[word ? 1 : 0]?.focus();
  }, [word]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await putTerm(port, { en, ja });
      dialog.current?.close();
    } catch (e) {
      setFailure(reason(e));
    }
  };
  return (
    <dialog ref={dialog} aria-labelledby="term-title" onClose={onClose}>
      <form onSubmit={(e) => void submit(e)}>
        <h2 id="term-title">用語集に足す</h2>
        <p lang="en" className="detail">{sentence.en}</p>
        <p className="detail">{sentence.ja}</p>
        <label><span>英語</span><input lang="en" value={en} spellCheck={false} onChange={(e) => setEn(e.target.value)} /></label>
        <label><span>訳</span><input value={ja} onChange={(e) => setJa(e.target.value)} /></label>
        <p className="detail">次に「開始」を押したときから使います。同じ英語があれば、訳を書き換えます。</p>
        {failure && <p className="status fail" role="alert">{failure}</p>}
        <div className="row">
          <button type="submit" className="primary" disabled={!en.trim() || !ja.trim()}>足す</button>
          <button type="button" onClick={() => dialog.current?.close()}>やめる</button>
        </div>
      </form>
    </dialog>
  );
}
