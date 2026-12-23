"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  Clock,
  Copy,
  Mic,
  MicOff,
  Plug,
  Send,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Volume2,
  VolumeX,
  Wrench,
  X,
} from "lucide-react";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

type ToolTrace = {
  tool: string;
  args?: Record<string, unknown>;
  latency_ms?: number;
  result?: Record<string, unknown>;
};

type SafetyReceipt = {
  diet_check: string;
  allergen_check: string;
  budget_check: string;
  store_open_check: string;
  delivery_check: string;
};

type PreviewData = {
  confirmation_id: string;
  expires_at: string;
  requires_high_value_ack: boolean;
  safety_receipt: SafetyReceipt;
  cart: CartData;
};

type CartData = {
  items: { dish_id: string; name: string; unit_price: number; quantity: number; line_total: number; diet_type: string; spice_level: string }[];
  restaurant: { restaurant_id: string; name: string; is_open: boolean } | null;
  subtotal: number;
  delivery_fee: number;
  total_amount: number;
  eta_minutes: number | null;
  default_budget: number;
  exceeds_default_budget: boolean;
  requires_high_value_ack: boolean;
};

type OrderData = {
  order_id: string;
  status: string;
  restaurant_name: string;
  total_amount: number;
  eta_minutes: number;
};

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
  traces?: ToolTrace[];
  preview?: PreviewData;
};

type UserProfile = {
  id: string;
  email: string;
  name: string;
  city: string;
  address: string;
  diet: "veg" | "jain" | "eggetarian" | "nonveg";
  allergens: string[];
  default_budget: number;
};

const ORDER_STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

export default function HomePage() {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [cart, setCart] = useState<CartData | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      role: "assistant",
      content:
        "Namaste! I'm **Twiggy Genie**. Tell me what you're craving (English or Hinglish) — e.g. *\"order something spicy under ₹300 in 30 mins\"*.",
    },
  ]);
  const [input, setInput] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [pendingConfirmId, setPendingConfirmId] = useState<string | null>(null);
  const [highValueAck, setHighValueAck] = useState(false);
  const [activeOrder, setActiveOrder] = useState<OrderData | null>(null);
  const [envCtx, setEnvCtx] = useState<{ ist_time?: string; meal_slot?: string; weather?: string } | null>(null);

  // Auth / Quick Profile modal state
  const [diet, setDiet] = useState<"veg" | "jain" | "eggetarian" | "nonveg">("veg");
  const [allergensInput, setAllergensInput] = useState("peanut");
  const [city, setCity] = useState("Bengaluru");
  const [budget, setBudget] = useState(500);
  const [showMcpModal, setShowMcpModal] = useState(false);

  // Voice (Bonus)
  const [listening, setListening] = useState(false);
  const [ttsEnabled, setTtsEnabled] = useState(false);
  const chatEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, activeOrder]);

  useEffect(() => {
    const saved = localStorage.getItem("twiggy_token");
    if (saved) {
      setToken(saved);
      hydrateSession(saved);
    }
  }, []);

  async function hydrateSession(tok: string) {
    try {
      const [meRes, cartRes, ctxRes] = await Promise.all([
        fetch(`${API_URL}/api/auth/me`, { headers: { Authorization: `Bearer ${tok}` } }),
        fetch(`${API_URL}/api/cart`, { headers: { Authorization: `Bearer ${tok}` } }),
        fetch(`${API_URL}/api/context`, { headers: { Authorization: `Bearer ${tok}` } }),
      ]);
      if (!meRes.ok) {
        localStorage.removeItem("twiggy_token");
        setToken(null);
        return;
      }
      setUser(await meRes.json());
      if (cartRes.ok) setCart(await cartRes.json());
      if (ctxRes.ok) {
        const c = await ctxRes.json();
        setEnvCtx(c.env);
      }
    } catch {
      // Backend might be offline
    }
  }

  async function createQuickSession(e: React.FormEvent) {
    e.preventDefault();
    const allergens = allergensInput
      .split(",")
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean);
    const res = await fetch(`${API_URL}/api/eval/token`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ diet, allergens, city, budget: Number(budget) || 500 }),
    });
    if (!res.ok) return;
    const data = await res.json();
    localStorage.setItem("twiggy_token", data.token);
    setToken(data.token);
    await hydrateSession(data.token);
  }

  async function refreshCart(tok: string) {
    const res = await fetch(`${API_URL}/api/cart`, { headers: { Authorization: `Bearer ${tok}` } });
    if (res.ok) setCart(await res.json());
  }

  async function startOrderTrackingSSE(tok: string, orderId: string) {
    try {
      const res = await fetch(`${API_URL}/api/orders/${orderId}/events`, {
        headers: { Authorization: `Bearer ${tok}` },
      });
      if (!res.body) return;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n\n");
        buf = lines.pop() || "";
        for (const block of lines) {
          if (!block.startsWith("data: ")) continue;
          const payload = JSON.parse(block.slice(6));
          setActiveOrder((prev) => ({
            order_id: payload.order_id || prev?.order_id || orderId,
            status: payload.status,
            restaurant_name: payload.restaurant_name || prev?.restaurant_name || "Restaurant",
            total_amount: payload.total_amount ?? prev?.total_amount ?? 0,
            eta_minutes: payload.eta_minutes ?? prev?.eta_minutes ?? 30,
          }));
        }
      }
    } catch {
      // Ignore stream close
    }
  }

  async function sendMessage(textOverride?: string) {
    const text = (textOverride ?? input).trim();
    if (!text || !token || isStreaming) return;
    setInput("");
    const nextMessages: ChatMessage[] = [...messages, { role: "user", content: text }];
    setMessages([...nextMessages, { role: "assistant", content: "", traces: [] }]);
    setIsStreaming(true);

    try {
      const res = await fetch(`${API_URL}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          messages: nextMessages.map((m) => ({ role: m.role, content: m.content })),
          pending_confirmation_id: pendingConfirmId,
        }),
      });
      if (!res.body) throw new Error("No response stream");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let finalReply = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const chunks = buf.split("\n\n");
        buf = chunks.pop() || "";

        for (const chunk of chunks) {
          if (!chunk.startsWith("data: ")) continue;
          const ev = JSON.parse(chunk.slice(6));

          setMessages((prev) => {
            const copy = [...prev];
            const last = { ...copy[copy.length - 1] };
            const traces = [...(last.traces || [])];

            if (ev.type === "tool_call") {
              traces.push({ tool: ev.tool, args: ev.args });
              last.traces = traces;
            } else if (ev.type === "tool_result") {
              const idx = traces.findLastIndex((t) => t.tool === ev.tool && !t.result);
              if (idx >= 0) {
                traces[idx] = { ...traces[idx], latency_ms: ev.latency_ms, result: ev.result };
              }
              last.traces = traces;
            } else if (ev.type === "preview_ready") {
              last.preview = ev.preview;
              setPendingConfirmId(ev.preview.confirmation_id);
              setHighValueAck(false);
            } else if (ev.type === "order_placed") {
              setPendingConfirmId(null);
              setActiveOrder(ev.order);
              startOrderTrackingSSE(token, ev.order.order_id);
            } else if (ev.type === "token") {
              last.content += ev.text;
              finalReply = last.content;
            } else if (ev.type === "error") {
              last.content = ev.message;
            }
            copy[copy.length - 1] = last;
            return copy;
          });
        }
      }

      await refreshCart(token);
      if (ttsEnabled && finalReply && typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.speak(new SpeechSynthesisUtterance(finalReply.replace(/[*_`]/g, "")));
      }
    } finally {
      setIsStreaming(false);
    }
  }

  async function handleApproveOrder(preview: PreviewData) {
    if (!token) return;
    const res = await fetch(`${API_URL}/api/chat/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({
        confirmation_id: preview.confirmation_id,
        confirm_high_value: preview.requires_high_value_ack ? highValueAck : false,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: `Approval blocked: ${data?.detail?.message || "Failed to place order"}` },
      ]);
      return;
    }
    setPendingConfirmId(null);
    setActiveOrder(data);
    await refreshCart(token);
    startOrderTrackingSSE(token, data.order_id);
    setMessages((prev) => [
      ...prev,
      {
        role: "assistant",
        content: `Order **#${data.order_id.slice(0, 8)}** placed at **${data.restaurant_name}** (₹${data.total_amount}). Live updates are streaming below!`,
      },
    ]);
  }

  async function handleCancelOrder() {
    if (!token || !activeOrder) return;
    const res = await fetch(`${API_URL}/api/orders/${activeOrder.order_id}/cancel`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
    if (res.ok) {
      const data = await res.json();
      setActiveOrder((prev) => (prev ? { ...prev, status: data.status } : null));
    }
  }

  function toggleVoice() {
    if (typeof window === "undefined") return;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const SpeechRec = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRec) {
      alert("Voice recognition is supported in Chrome/Edge.");
      return;
    }
    const rec = new SpeechRec();
    rec.lang = "en-IN";
    rec.interimResults = false;
    setListening(true);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    rec.onresult = (e: any) => {
      const transcript = e.results[0][0].transcript;
      setListening(false);
      sendMessage(transcript);
    };
    rec.onerror = () => setListening(false);
    rec.onend = () => setListening(false);
    rec.start();
  }

  if (!token || !user) {
    return (
      <main className="min-h-screen flex items-center justify-center p-6 bg-gradient-to-br from-orange-50 via-stone-50 to-amber-50">
        <div className="w-full max-w-md bg-white rounded-2xl shadow-lg border border-stone-200 p-7">
          <div className="flex items-center gap-2.5 mb-2">
            <div className="w-9 h-9 rounded-xl bg-saffron-500 text-white flex items-center justify-center">
              <Sparkles className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-xl font-bold tracking-tight">Twiggy Genie</h1>
              <p className="text-xs text-stone-500">Safe AI food ordering over MCP</p>
            </div>
          </div>

          <form onSubmit={createQuickSession} className="mt-5 space-y-4">
            <div>
              <label className="block text-xs font-medium text-stone-600 mb-1">Diet Preference</label>
              <select
                value={diet}
                onChange={(e) => setDiet(e.target.value as typeof diet)}
                className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
              >
                <option value="veg">Vegetarian</option>
                <option value="jain">Jain (No Onion/Garlic/Root)</option>
                <option value="eggetarian">Eggetarian</option>
                <option value="nonveg">Non-Vegetarian</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-stone-600 mb-1">Allergens (comma-separated)</label>
              <input
                value={allergensInput}
                onChange={(e) => setAllergensInput(e.target.value)}
                placeholder="e.g. peanut, dairy, cashew"
                className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-medium text-stone-600 mb-1">City</label>
                <select
                  value={city}
                  onChange={(e) => setCity(e.target.value)}
                  className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
                >
                  <option>Bengaluru</option>
                  <option>Mumbai</option>
                  <option>Delhi</option>
                  <option>Hyderabad</option>
                  <option>Chennai</option>
                  <option>Pune</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-stone-600 mb-1">Default Budget (₹)</label>
                <input
                  type="number"
                  value={budget}
                  onChange={(e) => setBudget(Number(e.target.value))}
                  className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
                />
              </div>
            </div>
            <button
              type="submit"
              className="w-full bg-saffron-500 hover:bg-saffron-600 text-white font-semibold py-2.5 rounded-xl text-sm transition"
            >
              Start Ordering with Genie
            </button>
          </form>
        </div>
      </main>
    );
  }

  const budgetPct = cart ? Math.min(100, Math.round((cart.total_amount / Math.max(user.default_budget, 1)) * 100)) : 0;

  return (
    <div className="min-h-screen flex flex-col bg-stone-50">
      {/* Top Bar */}
      <header className="bg-white border-b border-stone-200 px-5 py-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-saffron-500 text-white flex items-center justify-center">
            <Sparkles className="w-4 h-4" />
          </div>
          <div>
            <h1 className="font-bold text-base leading-tight">Twiggy Genie</h1>
            <p className="text-xs text-stone-500">
              {user.city} · {envCtx?.meal_slot || "ready"} {envCtx?.weather ? `· ${envCtx.weather}` : ""}
            </p>
          </div>
          <span className="ml-2 px-2.5 py-0.5 rounded-full text-xs font-medium bg-emerald-50 text-emerald-700 border border-emerald-200">
            {user.diet.toUpperCase()}
          </span>
          {user.allergens.length > 0 && (
            <span className="px-2.5 py-0.5 rounded-full text-xs font-medium bg-rose-50 text-rose-700 border border-rose-200 flex items-center gap-1">
              <ShieldCheck className="w-3.5 h-3.5" /> No {user.allergens.join(", ")}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => setTtsEnabled((v) => !v)}
            className="px-2.5 py-1.5 rounded-lg border border-stone-200 text-xs flex items-center gap-1 hover:bg-stone-100"
            title="Toggle spoken replies"
          >
            {ttsEnabled ? <Volume2 className="w-3.5 h-3.5 text-saffron-500" /> : <VolumeX className="w-3.5 h-3.5" />}
            Voice Out
          </button>
          <button
            onClick={() => setShowMcpModal(true)}
            className="px-3 py-1.5 rounded-lg bg-stone-900 text-white text-xs font-medium flex items-center gap-1.5 hover:bg-stone-800"
          >
            <Plug className="w-3.5 h-3.5" /> Connect AI Assistant
          </button>
          <button
            onClick={() => {
              localStorage.removeItem("twiggy_token");
              setToken(null);
              setUser(null);
            }}
            className="px-2.5 py-1.5 rounded-lg border border-stone-200 text-xs hover:bg-stone-100"
          >
            Switch Profile
          </button>
        </div>
      </header>

      {/* Main 2-Pane Workspace */}
      <div className="flex-1 max-w-7xl w-full mx-auto grid grid-cols-1 lg:grid-cols-3 gap-5 p-4">
        {/* Left/Center: Chat + Traces + Safety Receipt + Live Tracker */}
        <section className="lg:col-span-2 bg-white rounded-2xl border border-stone-200 flex flex-col h-[calc(100vh-110px)]">
          <div className="flex-1 overflow-y-auto p-5 space-y-4">
            {messages.map((m, idx) => (
              <div key={idx} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}>
                {m.traces && m.traces.length > 0 && (
                  <div className="mb-2 space-y-1 w-full max-w-xl">
                    {m.traces.map((t, i) => (
                      <details key={i} className="text-xs bg-stone-50 border border-stone-200 rounded-lg px-3 py-1.5">
                        <summary className="cursor-pointer flex items-center justify-between font-mono text-stone-700">
                          <span className="flex items-center gap-1.5">
                            <Wrench className="w-3 h-3 text-saffron-500" />
                            {t.tool}
                          </span>
                          <span className="text-stone-400">{t.latency_ms !== undefined ? `${t.latency_ms}ms` : "running..."}</span>
                        </summary>
                        <pre className="mt-1.5 text-[11px] overflow-x-auto text-stone-600">
                          {JSON.stringify(t.result ?? t.args, null, 2)}
                        </pre>
                      </details>
                    ))}
                  </div>
                )}

                {m.content && (
                  <div
                    className={`max-w-xl rounded-2xl px-4 py-2.5 text-sm whitespace-pre-wrap ${
                      m.role === "user" ? "bg-saffron-500 text-white" : "bg-stone-100 text-stone-900"
                    }`}
                  >
                    {m.content}
                  </div>
                )}

                {m.preview && (
                  <div className="mt-3 w-full max-w-xl rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold uppercase tracking-wide text-emerald-800 flex items-center gap-1.5">
                        <ShieldCheck className="w-4 h-4" /> Safety Receipt
                      </span>
                      <span className="text-xs font-semibold text-stone-700">Total: ₹{m.preview.cart.total_amount}</span>
                    </div>
                    <ul className="text-xs space-y-1 text-stone-700">
                      <li>• <b>Diet:</b> {m.preview.safety_receipt.diet_check}</li>
                      <li>• <b>Allergens:</b> {m.preview.safety_receipt.allergen_check}</li>
                      <li>• <b>Budget:</b> {m.preview.safety_receipt.budget_check}</li>
                      <li>• <b>Store:</b> {m.preview.safety_receipt.store_open_check}</li>
                      <li>• <b>Delivery:</b> {m.preview.safety_receipt.delivery_check}</li>
                    </ul>
                    {m.preview.requires_high_value_ack && (
                      <label className="flex items-center gap-2 text-xs font-medium text-amber-800 bg-amber-50 p-2 rounded-lg border border-amber-200">
                        <input
                          type="checkbox"
                          checked={highValueAck}
                          onChange={(e) => setHighValueAck(e.target.checked)}
                        />
                        I explicitly confirm placing this high-value order (&gt;₹2,000).
                      </label>
                    )}
                    {pendingConfirmId === m.preview.confirmation_id && (
                      <button
                        onClick={() => handleApproveOrder(m.preview!)}
                        disabled={m.preview.requires_high_value_ack && !highValueAck}
                        className="w-full bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-semibold py-2 rounded-lg text-xs transition"
                      >
                        Approve &amp; Place Order (₹{m.preview.cart.total_amount})
                      </button>
                    )}
                  </div>
                )}
              </div>
            ))}

            {/* G3 Live Order Tracker */}
            {activeOrder && (
              <div className="rounded-xl border border-orange-200 bg-orange-50/60 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-xs font-bold text-saffron-600 uppercase">Live Order Tracking</p>
                    <p className="text-sm font-semibold">{activeOrder.restaurant_name} · ₹{activeOrder.total_amount}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-medium px-2.5 py-1 rounded-full bg-white border border-orange-200 flex items-center gap-1">
                      <Clock className="w-3.5 h-3.5 text-saffron-500" /> {activeOrder.eta_minutes}m
                    </span>
                    {["PLACED", "ACCEPTED"].includes(activeOrder.status) && (
                      <button
                        onClick={handleCancelOrder}
                        className="text-xs px-2.5 py-1 rounded-lg bg-rose-600 text-white hover:bg-rose-700"
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                </div>
                <div className="grid grid-cols-5 gap-1.5">
                  {ORDER_STEPS.map((step) => {
                    const activeIdx = ORDER_STEPS.indexOf(activeOrder.status);
                    const stepIdx = ORDER_STEPS.indexOf(step);
                    const done = activeOrder.status !== "CANCELLED" && stepIdx <= activeIdx;
                    return (
                      <div key={step} className="text-center">
                        <div className={`h-1.5 rounded-full mb-1 ${done ? "bg-saffron-500" : "bg-stone-200"}`} />
                        <span className={`text-[10px] font-medium ${done ? "text-stone-900" : "text-stone-400"}`}>
                          {step.replace(/_/g, " ")}
                        </span>
                      </div>
                    );
                  })}
                </div>
                {activeOrder.status === "CANCELLED" && (
                  <p className="text-xs font-semibold text-rose-600">Order Cancelled</p>
                )}
              </div>
            )}

            <div ref={chatEndRef} />
          </div>

          {/* Input Bar */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendMessage();
            }}
            className="border-t border-stone-200 p-3 flex items-center gap-2"
          >
            <button
              type="button"
              onClick={toggleVoice}
              className={`p-2.5 rounded-xl border ${
                listening ? "bg-rose-500 text-white border-rose-500" : "border-stone-200 text-stone-600 hover:bg-stone-100"
              }`}
              title="Voice ordering"
            >
              {listening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
            </button>
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask Genie in English or Hinglish..."
              className="flex-1 rounded-xl border border-stone-200 px-3.5 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-saffron-500"
            />
            <button
              type="submit"
              disabled={isStreaming}
              className="bg-saffron-500 hover:bg-saffron-600 disabled:opacity-50 text-white px-4 py-2 rounded-xl text-sm font-medium flex items-center gap-1.5"
            >
              <Send className="w-4 h-4" /> Send
            </button>
          </form>
        </section>

        {/* Right: Live Cart Panel */}
        <aside className="bg-white rounded-2xl border border-stone-200 p-5 flex flex-col justify-between h-[calc(100vh-110px)]">
          <div className="space-y-4 overflow-y-auto">
            <div className="flex items-center justify-between">
              <h2 className="font-bold text-base flex items-center gap-2">
                <ShoppingBag className="w-4 h-4 text-saffron-500" /> Live Cart
              </h2>
              {cart?.eta_minutes && (
                <span className="text-xs text-stone-500">ETA ~{cart.eta_minutes} min</span>
              )}
            </div>

            {!cart || cart.items.length === 0 ? (
              <p className="text-sm text-stone-400 py-8 text-center">Your cart is empty. Ask Genie to add dishes!</p>
            ) : (
              <div className="space-y-3">
                <p className="text-xs font-semibold text-stone-500 uppercase">{cart.restaurant?.name}</p>
                {cart.items.map((item) => (
                  <div key={item.dish_id} className="flex items-center justify-between text-sm border-b border-stone-100 pb-2">
                    <div>
                      <p className="font-medium">{item.name}</p>
                      <p className="text-xs text-stone-400">
                        {item.quantity} × ₹{item.unit_price} · {item.spice_level}
                      </p>
                    </div>
                    <span className="font-semibold">₹{item.line_total}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="border-t border-stone-200 pt-4 space-y-3">
            <div>
              <div className="flex justify-between text-xs mb-1">
                <span className="text-stone-500">Default Budget Meter</span>
                <span className={cart?.exceeds_default_budget ? "text-amber-600 font-semibold" : "text-stone-700"}>
                  ₹{cart?.total_amount || 0} / ₹{user.default_budget}
                </span>
              </div>
              <div className="h-2 bg-stone-100 rounded-full overflow-hidden">
                <div
                  className={`h-full transition-all ${
                    cart?.requires_high_value_ack
                      ? "bg-rose-500"
                      : cart?.exceeds_default_budget
                        ? "bg-amber-500"
                        : "bg-emerald-500"
                  }`}
                  style={{ width: `${budgetPct}%` }}
                />
              </div>
            </div>

            <div className="text-xs space-y-1 text-stone-600">
              <div className="flex justify-between">
                <span>Subtotal</span>
                <span>₹{cart?.subtotal || 0}</span>
              </div>
              <div className="flex justify-between">
                <span>Delivery Fee</span>
                <span>{cart?.delivery_fee === 0 && (cart?.subtotal || 0) > 0 ? "FREE" : `₹${cart?.delivery_fee || 0}`}</span>
              </div>
              <div className="flex justify-between text-sm font-bold text-stone-900 pt-1">
                <span>Total</span>
                <span>₹{cart?.total_amount || 0}</span>
              </div>
            </div>
          </div>
        </aside>
      </div>

      {/* Connect Any AI Assistant (MCP) Modal */}
      {showMcpModal && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl max-w-lg w-full p-6 space-y-4 shadow-xl">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-base flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-emerald-600" /> Connect Any MCP Assistant
              </h3>
              <button onClick={() => setShowMcpModal(false)} className="text-stone-400 hover:text-stone-700">
                <X className="w-5 h-5" />
              </button>
            </div>
            <p className="text-xs text-stone-600">
              Use this Streamable HTTP MCP endpoint in <b>Claude Desktop</b>, <b>Cursor</b>, or <b>MCP Inspector</b>:
            </p>
            <pre className="bg-stone-900 text-stone-100 p-3 rounded-xl text-xs overflow-x-auto">
{JSON.stringify(
  {
    mcpServers: {
      "twiggy-genie": {
        url: `${API_URL}/mcp/`,
        headers: {
          Authorization: `Bearer ${token}`,
        },
      },
    },
  },
  null,
  2
)}
            </pre>
            <button
              onClick={() => navigator.clipboard.writeText(token)}
              className="w-full py-2 rounded-xl border border-stone-200 text-xs font-medium flex items-center justify-center gap-1.5 hover:bg-stone-50"
            >
              <Copy className="w-3.5 h-3.5" /> Copy Bearer Token
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

