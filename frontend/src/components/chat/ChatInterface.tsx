import React, { useState, useRef, useEffect, useCallback } from "react";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ConsentStatus, DataInventory } from "@/lib/types";
import { useMemoryStatus } from "@/hooks/useMemoryStatus";
import SettingsModal, { type SettingsTab } from "../settings/SettingsModal";
import {
  ArrowUp,
  ChevronDown,
  ChevronsUpDown,
  FileBadge2,
  Loader2,
  Menu,
  MessageSquarePlus,
  Mic,
  MicOff,
  Plus,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";

interface Conversation {
  id: number;
  title: string;
}

interface Message {
  id?: string;
  note?: string;
  role: "user" | "assistant";
  content: string;
  timestamp?: string;
}

interface AutoResizeProps {
  minHeight: number;
  maxHeight?: number;
}

function useAutoResizeTextarea({ minHeight, maxHeight }: AutoResizeProps) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const adjustHeight = useCallback(
    (reset?: boolean) => {
      const textarea = textareaRef.current;
      if (!textarea) return;

      if (reset) {
        textarea.style.height = `${minHeight}px`;
        return;
      }

      textarea.style.height = `${minHeight}px`;
      const newHeight = Math.max(minHeight, Math.min(textarea.scrollHeight, maxHeight ?? Infinity));
      textarea.style.height = `${newHeight}px`;
    },
    [minHeight, maxHeight]
  );

  useEffect(() => {
    if (textareaRef.current) textareaRef.current.style.height = `${minHeight}px`;
  }, [minHeight]);

  return { textareaRef, adjustHeight };
}

function greeting() {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

const now = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

interface ChatInterfaceProps {
  onOpenCertificate?: (certificateId: string) => void;
}

export default function ChatInterface(_props: ChatInterfaceProps = {}) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [isListening, setIsListening] = useState(false);

  // Privacy & consent
  const [consentStatus, setConsentStatus] = useState<ConsentStatus | null>(null);
  const [dataInventory, setDataInventory] = useState<DataInventory | null>(null);
  const [isUpdatingConsent, setIsUpdatingConsent] = useState(false);

  // Navigation
  const [settingsTab, setSettingsTab] = useState<SettingsTab | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [search, setSearch] = useState("");

  const memory = useMemoryStatus();

  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversationId, setConversationId] = useState<number | null>(null);
  // The chat on screen, so a late reply is not shown in a different chat
  const viewRef = useRef(0);

  const { textareaRef, adjustHeight } = useAutoResizeTextarea({ minHeight: 52, maxHeight: 180 });

  const chatEndRef = useRef<HTMLDivElement>(null);
  const recognitionRef = useRef<any>(null);

  const fetchPrivacyData = useCallback(async () => {
    try {
      const [cRes, iRes] = await Promise.all([fetch("/api/v1/consent"), fetch("/api/v1/data-inventory")]);
      if (cRes.ok) setConsentStatus(await cRes.json());
      if (iRes.ok) setDataInventory(await iRes.json());
    } catch {
      // Backend may be starting
    }
  }, []);

  useEffect(() => {
    fetchPrivacyData();
  }, [fetchPrivacyData]);

  const fetchConversations = useCallback(async () => {
    try {
      const res = await fetch("/api/v1/conversations");
      if (res.ok) setConversations(await res.json());
    } catch {
      // Backend may be starting
    }
  }, []);

  useEffect(() => {
    fetchConversations();
  }, [fetchConversations]);

  const newChat = () => {
    viewRef.current += 1;
    setConversationId(null);
    setMessages([]);
    setIsLoading(false);
    setSidebarOpen(false);
  };

  const openChat = async (id: number) => {
    newChat();
    const view = viewRef.current;
    const res = await fetch(`/api/v1/conversations/${id}`);
    if (!res.ok || view !== viewRef.current) return;
    const data = await res.json();
    setConversationId(id);
    setMessages(data.messages);
  };

  const deleteChat = async (id: number) => {
    if (!window.confirm("Permanently delete this chat and what was learned from it?")) return;
    await fetch(`/api/v1/conversations/${id}`, { method: "DELETE" });
    if (id === conversationId) newChat();
    await Promise.all([fetchConversations(), fetchPrivacyData()]);
  };

  // After "Forget my data", nothing deleted may stay on screen
  const handleForgotten = () => {
    newChat();
    setInput("");
    fetchConversations();
    fetchPrivacyData();
  };

  const openSettings = (tab: SettingsTab) => {
    setSettingsTab(tab);
    setSidebarOpen(false);
  };

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading]);

  // Voice recognition setup
  useEffect(() => {
    const SpeechRecognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRecognition) return;

    const recognition = new SpeechRecognition();
    recognition.continuous = false;
    recognition.interimResults = true;
    recognition.lang = "en-US";
    recognition.onresult = (event: any) => {
      const transcript = Array.from(event.results)
        .map((r: any) => r[0].transcript)
        .join("");
      setInput(transcript);
      adjustHeight();
    };
    recognition.onerror = () => setIsListening(false);
    recognition.onend = () => setIsListening(false);
    recognitionRef.current = recognition;
  }, [adjustHeight]);

  const toggleVoice = () => {
    if (!recognitionRef.current) {
      alert("Speech recognition is not supported in this browser. Please use Chrome/Edge.");
      return;
    }
    if (isListening) {
      recognitionRef.current.stop();
      setIsListening(false);
    } else {
      recognitionRef.current.start();
      setIsListening(true);
    }
  };

  const handleToggleConsent = async (newConsent: boolean) => {
    setIsUpdatingConsent(true);
    try {
      const res = await fetch("/api/v1/consent", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ training_consent: newConsent, purpose: "model_training", policy_version: "1.0" }),
      });
      if (res.ok) {
        setConsentStatus(await res.json());
        await fetchPrivacyData();
      }
    } finally {
      setIsUpdatingConsent(false);
    }
  };

  const handleSend = async () => {
    const trimmed = input.trim();
    if (!trimmed || isLoading) return;

    setMessages((prev) => [...prev, { role: "user", content: trimmed, timestamp: now() }]);
    setInput("");
    adjustHeight(true);
    setIsLoading(true);
    const view = viewRef.current;

    try {
      const res = await fetch("/api/v1/conversations/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: trimmed, conversation_id: conversationId }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`);
      }

      fetchConversations();
      if (view !== viewRef.current) return;
      setConversationId(data.conversation_id);
      setMessages((prev) => [
        ...prev,
        { note: data.note, role: "assistant", content: data.reply, timestamp: now() },
      ]);
      await fetchPrivacyData();
    } catch (err: any) {
      if (view !== viewRef.current) return;
      setMessages((prev) => [...prev, { role: "assistant", content: err.message, timestamp: now() }]);
    } finally {
      if (view === viewRef.current) setIsLoading(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const isEmpty = messages.length === 0;

  // The composer moves between the welcome screen and the footer: keep focus on it
  useEffect(() => {
    textareaRef.current?.focus();
  }, [isEmpty, textareaRef]);

  const isConsentOn = consentStatus?.training_consent ?? false;
  const job = memory.status?.job;
  const filtered = conversations.filter((c) => c.title.toLowerCase().includes(search.trim().toLowerCase()));
  const canSend = input.trim() !== "" && !isLoading;

  const composer = (
    <div className="relative rounded-2xl border border-slate-200 bg-white shadow-[0_12px_40px_-16px_rgba(15,23,42,0.18)] transition focus-within:border-indigo-200 focus-within:shadow-[0_12px_40px_-16px_rgba(79,70,229,0.35)]">
      <div className="flex gap-2 px-4 pt-3.5">
        <Sparkles className="mt-2.5 h-4 w-4 shrink-0 text-indigo-500" />
        <Textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            adjustHeight();
          }}
          onKeyDown={handleKeyDown}
          placeholder={isListening ? "Listening…" : "Ask anything or send a message…"}
          aria-label="Message"
          className="resize-none border-none px-0 text-[15px] focus-visible:ring-0"
          style={{ overflow: "hidden", height: 52 }}
        />
      </div>
      <div className="flex items-center justify-between gap-2 px-3 pb-3 pt-1">
        <div className="flex items-center gap-1.5">
          <button
            onClick={toggleVoice}
            title={isListening ? "Stop listening" : "Voice input"}
            className={cn(
              "inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition cursor-pointer",
              isListening
                ? "animate-pulse border-rose-200 bg-rose-50 text-rose-600"
                : "border-slate-200 text-slate-600 hover:bg-slate-50"
            )}
          >
            {isListening ? <MicOff className="h-3.5 w-3.5" /> : <Mic className="h-3.5 w-3.5" />}
            <span className="hidden sm:inline">{isListening ? "Stop" : "Voice"}</span>
          </button>
          <button
            onClick={() => openSettings("privacy")}
            title="Training consent"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 text-xs font-medium text-slate-600 transition hover:bg-slate-50 cursor-pointer"
          >
            {isConsentOn ? (
              <ShieldAlert className="h-3.5 w-3.5 text-amber-500" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-500" />
            )}
            <span className="hidden sm:inline">Training {isConsentOn ? "on" : "off"}</span>
          </button>
          <button
            onClick={() => openSettings("forget")}
            title="Forget my data"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 text-xs font-medium text-slate-600 transition hover:bg-slate-50 cursor-pointer"
          >
            <Trash2 className="h-3.5 w-3.5 text-slate-400" />
            <span className="hidden sm:inline">Forget</span>
          </button>
        </div>
        <button
          onClick={handleSend}
          disabled={!canSend}
          aria-label="Send message"
          className={cn(
            "flex h-9 w-9 items-center justify-center rounded-xl transition",
            canSend
              ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/25 hover:bg-indigo-500 cursor-pointer"
              : "bg-slate-100 text-slate-400"
          )}
        >
          {isLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
        </button>
      </div>
    </div>
  );

  const navItem = "flex w-full items-center gap-3 rounded-lg px-3 py-2 text-sm transition cursor-pointer";

  return (
    <div className="flex h-screen gap-3 bg-[hsl(var(--background))] p-0 sm:p-3">
      {/* Mobile backdrop */}
      {sidebarOpen && (
        <div className="fixed inset-0 z-30 bg-slate-900/20 backdrop-blur-[2px] md:hidden" onClick={() => setSidebarOpen(false)} />
      )}

      {/* Sidebar */}
      <aside
        className={cn(
          "z-40 w-72 shrink-0 flex-col rounded-2xl border border-slate-200 bg-white md:flex md:w-64",
          sidebarOpen ? "fixed inset-y-3 left-3 flex shadow-2xl" : "hidden"
        )}
      >
        <div className="flex items-center justify-between px-4 pb-3 pt-4">
          <div className="flex items-center gap-2">
            <img src="/logo-mark.png" alt="" className="h-8 w-8 object-contain mix-blend-multiply" />
            <span className="text-[15px] font-semibold text-indigo-700">CryptoForget</span>
          </div>
          <button
            onClick={() => setSidebarOpen(false)}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 md:hidden"
            aria-label="Close menu"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="px-3">
          <label className="flex h-9 items-center gap-2 rounded-lg border border-slate-200 bg-slate-50/60 px-2.5 text-sm focus-within:border-indigo-300 focus-within:bg-white">
            <Search className="h-3.5 w-3.5 text-slate-400" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search chats"
              className="w-full bg-transparent text-sm text-slate-800 outline-none placeholder:text-slate-400"
            />
          </label>
        </div>

        <nav className="mt-3 space-y-0.5 px-3">
          <button onClick={newChat} className={cn(navItem, "text-slate-700 hover:bg-slate-100")}>
            <MessageSquarePlus className="h-4 w-4 text-slate-500" /> New chat
          </button>
          <button onClick={() => openSettings("forget")} className={cn(navItem, "text-slate-700 hover:bg-slate-100")}>
            <Trash2 className="h-4 w-4 text-slate-500" /> Forget my data
          </button>
          <button
            onClick={() => openSettings("certificates")}
            className={cn(navItem, "text-slate-700 hover:bg-slate-100")}
          >
            <FileBadge2 className="h-4 w-4 text-slate-500" /> Certificates
          </button>
          <button onClick={() => openSettings("privacy")} className={cn(navItem, "text-slate-700 hover:bg-slate-100")}>
            <Settings className="h-4 w-4 text-slate-500" /> Settings
          </button>
        </nav>

        <div className="mx-4 my-3 border-t border-slate-100" />

        <p className="px-5 pb-1.5 text-xs font-medium text-slate-400">Recent chats</p>
        <div className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-3 scroll-thin">
          {filtered.length === 0 ? (
            <p className="px-2 py-2 text-xs text-slate-400">
              {search ? "No chats match your search." : "Your conversations will appear here."}
            </p>
          ) : (
            filtered.map((c) => (
              <div
                key={c.id}
                className={cn(
                  "group flex items-center rounded-lg text-sm transition",
                  c.id === conversationId ? "bg-indigo-50 text-indigo-700" : "text-slate-600 hover:bg-slate-100"
                )}
              >
                <button onClick={() => openChat(c.id)} className="flex-1 truncate px-3 py-2 text-left cursor-pointer">
                  {c.title}
                </button>
                <button
                  onClick={() => deleteChat(c.id)}
                  className="px-2 text-slate-400 opacity-0 transition hover:text-rose-500 focus:opacity-100 group-hover:opacity-100 cursor-pointer"
                  title="Delete chat"
                  aria-label={`Delete ${c.title}`}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))
          )}
        </div>

        {/* Profile / privacy card */}
        <button
          onClick={() => openSettings("privacy")}
          className="m-3 flex items-center gap-3 rounded-xl border border-slate-200 p-2.5 text-left transition hover:bg-slate-50 cursor-pointer"
        >
          <img src="/logo-mark.png" alt="" className="h-8 w-8 shrink-0 object-contain mix-blend-multiply" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-slate-900">Private workspace</p>
            <p className="truncate text-xs text-slate-500">
              Training {isConsentOn ? "on" : "off"} · {dataInventory?.total_messages_stored ?? 0} messages
            </p>
          </div>
          <ChevronsUpDown className="h-4 w-4 shrink-0 text-slate-400" />
        </button>
      </aside>

      {/* Main panel */}
      <section className="relative flex min-w-0 flex-1 flex-col overflow-hidden border-slate-200 bg-white sm:rounded-2xl sm:border">
        <header className="flex items-center justify-between gap-3 px-4 py-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-2">
            <button
              onClick={() => setSidebarOpen(true)}
              className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 md:hidden"
              aria-label="Open menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <label className="relative inline-flex h-9 items-center gap-2 rounded-xl border border-slate-200 pl-2.5 pr-8 text-sm font-medium text-slate-800 transition hover:bg-slate-50">
              <img src="/logo-mark.png" alt="" className="h-5 w-5 object-contain mix-blend-multiply" />
              <select
                value={memory.status?.model ?? ""}
                disabled={!memory.status}
                onChange={(e) => memory.switchModel(e.target.value)}
                aria-label="Model"
                className="max-w-[9rem] cursor-pointer appearance-none truncate bg-transparent outline-none sm:max-w-none"
              >
                {!memory.status && <option value="">Loading…</option>}
                {memory.status?.models.map((m) => (
                  <option key={m} value={m}>
                    {m.split("/")[1] ?? m}
                  </option>
                ))}
              </select>
              <ChevronDown className="pointer-events-none absolute right-2.5 h-4 w-4 text-slate-400" />
            </label>
            {job && (job.status === "running" || job.status === "failed") && (
              <span
                title={job.message}
                className={cn(
                  "hidden max-w-xs items-center gap-1.5 truncate rounded-full px-3 py-1 text-xs sm:inline-flex",
                  job.status === "failed" ? "bg-rose-50 text-rose-600" : "bg-indigo-50 text-indigo-600"
                )}
              >
                {job.status === "running" && <Loader2 className="h-3 w-3 shrink-0 animate-spin" />}
                <span className="truncate">
                  {job.status === "failed" ? `Memory update failed: ${job.message}` : job.message}
                </span>
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" onClick={newChat} className="h-9 rounded-xl px-3.5">
              <Plus className="h-4 w-4" />
              <span className="hidden sm:inline">New chat</span>
            </Button>
            <button
              onClick={() => openSettings("privacy")}
              aria-label="Settings"
              title="Settings"
              className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 text-slate-500 transition hover:bg-slate-50 hover:text-slate-800 cursor-pointer"
            >
              <Settings className="h-4 w-4" />
            </button>
          </div>
        </header>

        {isEmpty ? (
          <div className="relative flex flex-1 flex-col items-center justify-center overflow-y-auto px-4 pb-16">
            {/* Soft backdrop glow */}
            <div className="pointer-events-none absolute left-1/2 top-[58%] h-72 w-[38rem] max-w-full -translate-x-1/2 -translate-y-1/2 rounded-full bg-gradient-to-r from-indigo-100/70 via-violet-100/50 to-emerald-100/50 blur-3xl" />
            <div className="relative w-full max-w-2xl">
              <div className="flex flex-col items-center text-center">
                <img src="/logo-mark.png" alt="CryptoForget" className="orb-float mb-5 h-24 w-24 object-contain mix-blend-multiply" />
                <h1 className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-[32px] sm:leading-tight">
                  {greeting()}
                  <br />
                  How can I <span className="text-indigo-600">assist you today?</span>
                </h1>
                <p className="mt-3 text-sm text-slate-500">
                  Private by default. Forget any day's conversations whenever you like.
                </p>
              </div>
              <div className="mt-8">{composer}</div>
            </div>
          </div>
        ) : (
          <>
            <main className="flex-1 overflow-y-auto px-4 scroll-thin">
              <div className="mx-auto max-w-3xl space-y-6 py-6">
                {messages.map((m, idx) =>
                  m.role === "user" ? (
                    <div key={idx} className="flex justify-end">
                      <div className="max-w-[85%] rounded-2xl rounded-br-md bg-slate-100 px-4 py-2.5 text-[15px] leading-relaxed text-slate-900">
                        <p className="whitespace-pre-wrap">{m.content}</p>
                        {m.timestamp && <span className="mt-1 block text-right text-[11px] text-slate-400">{m.timestamp}</span>}
                      </div>
                    </div>
                  ) : (
                    <div key={idx} className="flex gap-3">
                      <img src="/logo-mark.png" alt="" className="mt-0.5 h-8 w-8 shrink-0 object-contain mix-blend-multiply" />
                      <div className="min-w-0 max-w-[85%] text-[15px] leading-relaxed text-slate-800">
                        <p className="whitespace-pre-wrap">{m.content}</p>
                        {m.note && (
                          <p className="mt-2 inline-block rounded-lg bg-amber-50 px-2.5 py-1 text-xs text-amber-700">
                            {m.note}
                          </p>
                        )}
                        {m.timestamp && <span className="mt-1 block text-[11px] text-slate-400">{m.timestamp}</span>}
                      </div>
                    </div>
                  )
                )}

                {isLoading && (
                  <div className="flex items-center gap-3">
                    <img src="/logo-mark.png" alt="" className="orb-float h-8 w-8 shrink-0 object-contain mix-blend-multiply" />
                    <div className="flex gap-1" aria-label="Assistant is typing">
                      {[0, 150, 300].map((d) => (
                        <span
                          key={d}
                          className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-400"
                          style={{ animationDelay: `${d}ms` }}
                        />
                      ))}
                    </div>
                  </div>
                )}
                <div ref={chatEndRef} />
              </div>
            </main>
            <footer className="px-4 pb-4 pt-2">
              <div className="mx-auto max-w-3xl">
                {composer}
                <p className="mt-2 text-center text-[11px] text-slate-400">
                  Press Enter to send · Shift + Enter for a new line
                </p>
              </div>
            </footer>
          </>
        )}
      </section>

      {settingsTab && (
        <SettingsModal
          tab={settingsTab}
          onTabChange={setSettingsTab}
          onClose={() => setSettingsTab(null)}
          consentStatus={consentStatus}
          dataInventory={dataInventory}
          isUpdatingConsent={isUpdatingConsent}
          onToggleConsent={handleToggleConsent}
          memoryStatus={memory.status}
          refreshMemory={memory.refresh}
          onForgotten={handleForgotten}
        />
      )}
    </div>
  );
}
