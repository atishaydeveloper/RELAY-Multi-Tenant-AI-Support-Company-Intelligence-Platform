import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, ImagePlus, LifeBuoy, LogOut, Mail, RotateCcw, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useCompany } from "@/lib/company-context";
import { cn } from "@/lib/utils";
import { continueConversation, getConversation, startConversation } from "@/lib/support-api.functions";
import { mapHistory, mapReply, isEscalated, imageProblem, canContinueConversation, conversationStoreKey, type UiMsg } from "@/lib/support-api";
import { consumeReplyUpdates } from "@/lib/support-replies";
import { streamReply } from "@/lib/support-stream";
import { currentToken, customerAuth, useCustomerSession } from "@/lib/customer-auth";
import { SignInCard } from "./SignInCard";
import { ChatImage } from "./ChatImage";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

type Msg = UiMsg & { id: number };
let uid = 1;
// [DIAG] Temporary diagnostics for the empty-message-with-image investigation. Remove after diagnosis.
let diagSendId = 0;
const diag = (...args: unknown[]) => console.log("[DIAG]", new Date().toISOString(), ...args);
const withIds = (l: UiMsg[]): Msg[] => l.map((m) => ({ ...m, id: uid++ }));

export function ChatPanel({ compact = false }: { compact?: boolean }) {
  const { session, ready } = useCustomerSession();
  const { active } = useCompany();
  const diagUserId = session?.user.id ?? null;
  useEffect(() => { diag("ChatPanel mounted"); return () => diag("ChatPanel unmounted"); }, []);
  useEffect(() => { diag("ChatPanel session", { ready, userId: diagUserId }); }, [ready, diagUserId]);
  if (!ready) return <div className="h-full bg-paper" />;
  if (!session) return <SignInCard />;
  return <Chat compact={compact} userId={session.user.id} key={`${session.user.id}:${active?.id ?? "default"}`} />;
}

function Chat({ compact, userId }: { compact: boolean; userId: string }) {
  const { active } = useCompany();
  const store = conversationStoreKey(userId, active?.id);
  const legacyStore = conversationStoreKey(userId);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [convId, setConvId] = useState<string | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [replyText, setReplyText] = useState("");
  const requestVersion = useRef(0);
  const streamAbort = useRef<AbortController | null>(null);
  type Attach = { name: string; type: string; base64: string; preview: string };
  const [image, setImage] = useState<Attach | null>(null);
  const [error, setError] = useState<{ text: string; retry: string; image: Attach | null; restoreId?: string } | null>(null);
  const [readingImage, setReadingImage] = useState(false);
  const imageVersion = useRef(0);
  const [fileNote, setFileNote] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const diagTextareaRef = useRef<HTMLTextAreaElement>(null); // read-only, for logging only
  useEffect(() => { diag("Chat mounted", { userId }); return () => diag("Chat unmounted", { userId }); }, [userId]);
  useEffect(() => { diag("input state", { length: input.length, value: input }); }, [input]);
  useEffect(() => { diag("image state", { attached: !!image, name: image?.name ?? null }); }, [image]);
  function diagSubmit(source: "enter-key" | "form-submit") {
    const dom = diagTextareaRef.current?.value ?? null;
    diag("submit", { source, nextSendId: diagSendId + 1, stateInput: input, stateLength: input.length, domValue: dom, domLength: dom?.length ?? null, imageAttached: !!image, waiting, readingImage });
  }

  function pick(f: File) {
    const problem = imageProblem(f.type, f.size);
    diag("image pick started", { name: f.name, type: f.type, size: f.size, inputLength: input.length });
    if (problem) { diag("image rejected", { problem }); setFileNote(problem); return; }
    setFileNote(null);
    const version = ++imageVersion.current;
    setReadingImage(true);
    const reader = new FileReader();
    reader.onload = () => {
      diag("image read finished", { name: f.name, stale: version !== imageVersion.current, inputLengthInClosure: input.length, domLength: diagTextareaRef.current?.value.length ?? null });
      if (version !== imageVersion.current) return;
      const url = String(reader.result);
      setImage({ name: f.name, type: f.type, base64: url.slice(url.indexOf(",") + 1), preview: url });
      setReadingImage(false);
    };
    reader.onerror = () => {
      diag("image read failed", { name: f.name });
      if (version !== imageVersion.current) return;
      setReadingImage(false); setFileNote("That image couldn't be opened. Please choose it again.");
    };
    reader.readAsDataURL(f);
  }
  const [ended, setEnded] = useState(false);
  const [handedOver, setHandedOver] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: waiting ? "auto" : "smooth" });
  }, [msgs, waiting, error, replyText]);

  useEffect(() => () => { requestVersion.current += 1; imageVersion.current += 1; streamAbort.current?.abort(); }, []);

  const restore = useCallback(async (id: string) => {
    const version = ++requestVersion.current;
    setWaiting(true); setError(null);
    try {
      const token = await currentToken();
      if (version !== requestVersion.current) return;
      const result = await getConversation({ data: { token, id } });
      if (version !== requestVersion.current) return;
      if (result.ok) {
        if (result.data.conversation_id !== id) throw new Error("The restored history referenced a different conversation. Please try restoring your conversation again.");
        setConvId(id);
        setMsgs(withIds(mapHistory(result.data)));
        setEnded(!canContinueConversation(result.data.status));
        setHandedOver(isEscalated(result.data.status));
      } else if (result.status === 404) {
        localStorage.removeItem(store);
        localStorage.removeItem(legacyStore);
        setConvId(null); setMsgs([]); setEnded(false); setHandedOver(false);
      } else {
        setError({ text: result.error, retry: "", image: null, restoreId: id });
      }
    } catch (e) {
      if (version === requestVersion.current) setError({ text: e instanceof Error ? e.message : "Your conversation couldn't be restored.", retry: "", image: null, restoreId: id });
    } finally {
      if (version === requestVersion.current) setWaiting(false);
    }
  }, [store, legacyStore]);

  // Restore the last conversation after reload.
  useEffect(() => {
    const id = localStorage.getItem(store) || (store === legacyStore ? localStorage.getItem(legacyStore) : null);
    if (!id) return;
    void restore(id);
  }, [store, legacyStore, restore]);

  async function send(text: string, att: Attach | null = image, isRetry = false) {
    const message = text.trim();
    const sendId = ++diagSendId;
    diag("send() called", { sendId, textLength: text.length, messageLength: message.length, imageAttached: !!att, isRetry, waiting, readingImage, ended, restoreBlocked: !!error?.restoreId });
    if ((!message && !att) || waiting || readingImage || ended || error?.restoreId) return;
    if (!isRetry) setMsgs((m) => [...m, { id: uid++, role: "customer", text: message, ...(att ? { image: att.preview } : {}) }]);
    const version = ++requestVersion.current;
    setInput(""); setImage(null); setError(null); setReplyText(""); setWaiting(true);
    const payload = att ? { name: att.name, type: att.type, base64: att.base64 } : null;
    const controller = new AbortController();
    streamAbort.current = controller;
    let currentId = convId;
    let partial = "";
    try {
      const token = await currentToken();
      if (version !== requestVersion.current) return;
      const fallback = () => convId
        ? continueConversation({ data: { token, conversation_id: convId, message, image: payload } })
        : startConversation({ data: { token, message, image: payload, company_id: active?.id } });
      const response = await consumeReplyUpdates(streamReply({
        token,
        message,
        image: payload,
        signal: controller.signal,
        ...(convId ? { conversation_id: convId } : { company_id: active?.id }),
      }, fallback), (text) => {
        partial = text;
        if (version === requestVersion.current) setReplyText(text);
      }, (update) => {
        if (version !== requestVersion.current) return;
        const id = update.type === "conversation" ? update.id : update.type === "input_required" ? update.conversationId : null;
        if (id) { currentId = id; setConvId(id); localStorage.setItem(store, id); }
      });
      if (version !== requestVersion.current) return;
      setConvId(response.conversation_id); localStorage.setItem(store, response.conversation_id);
      setMsgs((m) => [...m, ...withIds(mapReply(response))]);
      setReplyText("");
      setEnded(!canContinueConversation(response.status, response.requires_input));
      setHandedOver(isEscalated(response.status));
    } catch (e) {
      if (version === requestVersion.current) {
        if (partial) setMsgs((m) => [...m, ...withIds([{ role: "assistant", kind: "text", text: partial }])]);
        setReplyText("");
        setError({ text: e instanceof Error ? e.message : "Something went wrong.", retry: message, image: att, ...(currentId ? { restoreId: currentId } : {}) });
      }
    } finally {
      if (version === requestVersion.current) { setWaiting(false); streamAbort.current = null; }
    }
  }

  function newChat() {
    diag("newChat() called");
    streamAbort.current?.abort();
    requestVersion.current += 1;
    imageVersion.current += 1;
    localStorage.removeItem(store);
    localStorage.removeItem(legacyStore);
    setMsgs([]); setConvId(null); setEnded(false); setHandedOver(false); setError(null); setReplyText(""); setWaiting(false);
    setInput(""); setImage(null); setFileNote(null); setReadingImage(false);
  }

  const suggestions = ["Where is my order?", "I need a refund", "Checkout isn't working"];

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="flex items-center justify-end gap-1 border-b bg-card px-3 py-1.5">
        {(msgs.length > 0 || error?.restoreId) && <Button variant="ghost" size="sm" onClick={newChat} disabled={waiting}>New chat</Button>}
        <Button variant="ghost" size="sm" onClick={() => { requestVersion.current += 1; imageVersion.current += 1; streamAbort.current?.abort(); void customerAuth().auth.signOut(); }} aria-label="Sign out">
          <LogOut className="h-4 w-4" />
        </Button>
      </div>
      <div ref={scroller} className={cn("flex-1 space-y-5 overflow-y-auto", compact ? "p-4" : "p-6 md:p-8")}>
        <AssistantRow><p className="leading-relaxed">{active.greeting}</p></AssistantRow>
        {msgs.length === 0 && !waiting && !error && (
          <div className="flex flex-wrap gap-2 pl-11">
            {suggestions.map((s) => (
              <Button key={s} variant="outline" size="sm" onClick={() => send(s, null)}>{s}</Button>
            ))}
          </div>
        )}
        {msgs.map((m) =>
          m.role === "customer" ? (
            <div key={m.id} className="flex animate-rise justify-end">
              <div className="max-w-[80%] space-y-2 rounded-2xl rounded-br-md bg-ink px-4 py-2.5 text-ink-foreground">
                {m.image && <ChatImage key={m.image} src={m.image} disabled={waiting} {...(convId && /^https?:\/\//.test(m.image) ? { refresh: () => void restore(convId) } : {})} />}
                {m.text && <p className="whitespace-pre-wrap break-words leading-relaxed">{m.text}</p>}
              </div>
            </div>
          ) : m.kind === "text" ? (<AssistantRow key={m.id}><MarkdownMessage content={m.text} /></AssistantRow>
          ) : (
            <AssistantRow key={m.id}><EscalationCard reference={m.ticket} /></AssistantRow>
          ),
        )}
        {replyText && (<AssistantRow><MarkdownMessage content={replyText} aria-busy={waiting} /></AssistantRow>)}
        {waiting && !replyText && (
          <div className="flex items-center gap-3 pl-11 text-sm text-muted-foreground">
            <span className="flex gap-1">
              {[0, 1, 2].map((i) => <span key={i} className="typing-dot h-1.5 w-1.5 rounded-full bg-primary" style={{ animationDelay: `${i * 0.15}s` }} />)}
            </span>
            Thinking…
          </div>
        )}
        {error && (
          <div className="ml-11 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-destructive/40 bg-card p-3 text-sm" role="alert">
            <span>{error.text}</span>
            <Button size="sm" variant="outline" disabled={waiting} onClick={() => error.restoreId ? void restore(error.restoreId) : void send(error.retry, error.image, true)}><RotateCcw className="h-3.5 w-3.5" /> Try again</Button>
          </div>
        )}
      </div>

      <div className={cn("border-t bg-card", compact ? "p-3" : "p-4")}>
        {handedOver && !ended && (
          <div className="mb-2 flex items-center justify-between text-xs text-muted-foreground px-1">
            <span>Our support team will follow up by email. You can continue chatting below.</span>
          </div>
        )}
        {ended ? (
          <div className="flex items-center justify-between gap-3 text-sm text-muted-foreground">
            <span>{handedOver ? "This chat was handed to our team." : "This conversation has ended."}</span>
            <Button variant="outline" size="sm" onClick={newChat}>New chat</Button>
          </div>
        ) : (
          <form onSubmit={(e) => { e.preventDefault(); diagSubmit("form-submit"); send(input); }} className="rounded-xl border bg-background shadow-soft focus-within:border-primary">
            {image && (
              <div className="flex items-center gap-2 px-3 pt-3">
                <div className="relative">
                  <img src={image.preview} alt="Image preview" className="h-16 rounded-md border" />
                  <Button type="button" size="icon" onClick={() => { diag("image removed", { inputLength: input.length }); setImage(null); }} className="absolute -right-2 -top-2 h-5 w-5 rounded-full bg-ink p-0.5 text-ink-foreground" aria-label="Remove image">
                    <X className="h-3 w-3" />
                  </Button>
                </div>
                <span className="truncate text-xs text-muted-foreground">{image.name}</span>
              </div>
            )}
            <textarea
              ref={diagTextareaRef}
              value={input}
              disabled={waiting || !!error?.restoreId}
              maxLength={500}
              onChange={(e) => { diag("textarea onChange", { length: e.target.value.length }); setInput(e.target.value); }}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); diagSubmit("enter-key"); send(input); } }}
              rows={compact ? 1 : 2}
              placeholder="Describe your issue…"
              className="block w-full resize-none bg-transparent px-4 pt-3 text-[15px] outline-none placeholder:text-muted-foreground"
            />
            <div className="flex items-center justify-between gap-2 px-2 pb-2">
              <input ref={fileRef} type="file" accept="image/png,image/jpeg,.png,.jpg,.jpeg" hidden disabled={waiting || readingImage || !!error?.restoreId} onChange={(e) => { const f = e.target.files?.[0]; if (f) pick(f); e.target.value = ""; }} />
              <div className="flex items-center gap-2">
                <Button type="button" variant="ghost" size="sm" disabled={waiting || readingImage || !!error?.restoreId} onClick={() => fileRef.current?.click()} className="text-muted-foreground" aria-label="Attach image">
                  <ImagePlus className="h-4 w-4" /> Image
                </Button>
                {fileNote && <span className="text-xs text-destructive">{fileNote}</span>}
              </div>
              <span className="ml-auto text-xs text-muted-foreground">{input.length}/500</span>
              <Button type="submit" size="icon" className="h-8 w-8 rounded-lg" disabled={waiting || readingImage || !!error?.restoreId || (!input.trim() && !image)} aria-label="Send">
                <ArrowUp className="h-4 w-4" />
              </Button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
function MarkdownMessage({
  content,
  ...props
}: {
  content: string;
  "aria-busy"?: boolean;
}) {
  return (
    <div
      className={cn(
        "break-words leading-relaxed",
        "[&_h1]:mb-3 [&_h1]:mt-5 [&_h1]:text-xl [&_h1]:font-bold",
        "[&_h2]:mb-2 [&_h2]:mt-5 [&_h2]:text-lg [&_h2]:font-semibold",
        "[&_h3]:mb-2 [&_h3]:mt-4 [&_h3]:font-semibold",
        "[&_p]:mb-3 last:[&_p]:mb-0",
        "[&_ul]:mb-3 [&_ul]:list-disc [&_ul]:space-y-1 [&_ul]:pl-6",
        "[&_ol]:mb-3 [&_ol]:list-decimal [&_ol]:space-y-1 [&_ol]:pl-6",
        "[&_li]:pl-1",
        "[&_strong]:font-semibold",
        "[&_a]:text-primary [&_a]:underline",
        "[&_blockquote]:my-3 [&_blockquote]:border-l-2 [&_blockquote]:pl-4 [&_blockquote]:text-muted-foreground",
        "[&_code]:rounded [&_code]:bg-muted [&_code]:px-1 [&_code]:py-0.5 [&_code]:text-sm",
        "[&_pre]:my-3 [&_pre]:overflow-x-auto [&_pre]:rounded-lg [&_pre]:bg-muted [&_pre]:p-3",
        "[&_pre_code]:bg-transparent [&_pre_code]:p-0",
        "[&_hr]:my-4 [&_hr]:border-border",
      )}
      {...props}
    >
      <ReactMarkdown remarkPlugins={[remarkGfm]}>
        {content}
      </ReactMarkdown>
    </div>
  );
}

function AssistantRow({ children }: { children: React.ReactNode }) {
  const { active } = useCompany();
  return (
    <div className="flex animate-rise gap-3">
      <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent font-display text-sm font-semibold text-accent-foreground">{active.name[0]}</div>
      <div className="min-w-0 flex-1 text-[15px] text-foreground">{children}</div>
    </div>
  );
}

function EscalationCard({ reference }: { reference: string }) {
  return (
    <div className="overflow-hidden rounded-xl border bg-card shadow-soft">
      <div className="flex items-center gap-2 bg-ink px-4 py-2.5 text-ink-foreground">
        <LifeBuoy className="h-4 w-4" /> <span className="text-sm font-medium">Passed to our support team</span>
        <span className="ml-auto font-mono text-xs opacity-80" title="Conversation reference">{reference}</span>
      </div>
      <div className="space-y-2 p-4 text-sm">
        <p className="leading-relaxed">I've shared everything you told me, so you won't need to repeat it.</p>
        <p className="flex items-center gap-2"><Mail className="h-4 w-4 text-primary" /> Our support team will follow up by email.</p>
      </div>
    </div>
  );
}
