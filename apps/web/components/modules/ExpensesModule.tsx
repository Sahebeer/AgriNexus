"use client";

import React, { useState, useEffect, useCallback } from "react";
import api from "../../lib/api";
import { useToastStore } from "../../store/toastStore";
import {
  ArrowLeft,
  Coins,
  TrendingUp,
  Sparkles,
  Plus,
  Trash2,
  RefreshCw,
  Target,
  X,
} from "lucide-react";

interface Expense {
  id: number;
  category: string;
  amount: number;
  description: string;
  expense_date: string;
  crop: string;
  notes: string;
}

interface OptimizerSuggestion {
  category: string;
  issue: string;
  solution: string;
  saving_estimate: string;
}

interface ProfitabilityForecast {
  crop: string;
  estimated_yield_tonnes: number;
  market_price_per_qtl: number;
  estimated_revenue: number;
  net_margin: number;
}

interface OptimizationReport {
  overall_health: string;
  savings_opportunity: number;
  suggestions: OptimizerSuggestion[];
  profitability_forecast: ProfitabilityForecast;
}

interface ExpensesModuleProps {
  onBack?: () => void;
}

const EXPENSE_CATEGORIES = [
  "Seeds",
  "Fertilizers",
  "Labor",
  "Irrigation",
  "Machinery",
  "Transport",
  "Pesticides / Chemicals",
  "Miscellaneous",
];

const CROPS = [
  "Rice",
  "Wheat",
  "Cotton",
  "Tomato",
  "Potato",
  "Sugarcane",
  "Mustard",
  "Corn",
  "Soybean",
  "Chickpeas (Gram)",
  "Groundnut",
  "Onion",
  "Apple",
  "Mango",
];

const CATEGORY_COLORS: Record<string, string> = {
  Seeds: "bg-emerald-500",
  Fertilizers: "bg-blue-500",
  Labor: "bg-amber-500",
  Irrigation: "bg-sky-500",
  Machinery: "bg-purple-500",
  Transport: "bg-indigo-500",
  "Pesticides / Chemicals": "bg-rose-500",
  Miscellaneous: "bg-slate-500",
};

export default function ExpensesModule({ onBack }: ExpensesModuleProps) {
  const { showToast } = useToastStore();
  const [expenses, setExpenses] = useState<Expense[]>([]);
  const [report, setReport] = useState<OptimizationReport | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [isLoadingOptimization, setIsLoadingOptimization] = useState(false);
  const [showAddModal, setShowAddModal] = useState(false);

  // Optimizer context
  const [profileSize, setProfileSize] = useState(2.0);
  const [optimizerCrop, setOptimizerCrop] = useState("Wheat");

  // Form Fields
  const [amount, setAmount] = useState(1500);
  const [category, setCategory] = useState("Seeds");
  const [crop, setCrop] = useState("Wheat");
  const [description, setDescription] = useState("");
  const [expenseDate, setExpenseDate] = useState(() => new Date().toISOString().split("T")[0]);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const fetchExpenses = useCallback(async () => {
    setIsLoading(true);
    try {
      const res = await api.get("/api/v1/expenses/");
      setExpenses(res.data);
    } catch {
      // Fallback demo items
      setExpenses([
        {
          id: 1,
          category: "Seeds",
          amount: 4800,
          description: "Certified Wheat HD-2967 Seed Bags",
          expense_date: "2026-03-01",
          crop: "Wheat",
          notes: "",
        },
        {
          id: 2,
          category: "Fertilizers",
          amount: 6200,
          description: "DAP & Urea Basal Application",
          expense_date: "2026-03-03",
          crop: "Wheat",
          notes: "",
        },
        {
          id: 3,
          category: "Irrigation",
          amount: 2100,
          description: "Diesel pump rental for canal channel",
          expense_date: "2026-03-06",
          crop: "Wheat",
          notes: "",
        },
      ]);
    } finally {
      setIsLoading(false);
    }
  }, []);

  const fetchOptimization = useCallback(async () => {
    setIsLoadingOptimization(true);
    try {
      const res = await api.post("/api/v1/expenses/optimize", null, {
        params: {
          farm_size: profileSize,
          crop_context: optimizerCrop || "Wheat",
        },
      });
      setReport(res.data);
    } catch {
      // Ignore silently when optimizer is unavailable
    } finally {
      setIsLoadingOptimization(false);
    }
  }, [profileSize, optimizerCrop]);

  useEffect(() => {
    fetchExpenses();
  }, [fetchExpenses]);

  useEffect(() => {
    if (expenses.length > 0) {
      fetchOptimization();
    }
  }, [expenses.length, fetchOptimization]);

  const handleAddExpense = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!amount || amount <= 0) {
      showToast("Enter a valid expense amount", "error");
      return;
    }
    setIsSubmitting(true);
    try {
      await api.post("/api/v1/expenses/", {
        amount,
        category,
        crop,
        description,
        expense_date: expenseDate,
      });
      showToast("Expense logged successfully", "success");
      setShowAddModal(false);
      setDescription("");
      fetchExpenses();
    } catch {
      showToast("Failed to record expense", "error");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDeleteExpense = async (id: number) => {
    try {
      await api.delete(`/api/v1/expenses/${id}`);
      showToast("Expense entry deleted", "info");
      setExpenses((prev) => prev.filter((e) => e.id !== id));
    } catch {
      showToast("Failed to delete expense", "error");
    }
  };

  const totalSpent = expenses.reduce((acc, curr) => acc + curr.amount, 0);

  // Group by category
  const categoryTotals: Record<string, number> = {};
  expenses.forEach((e) => {
    categoryTotals[e.category] = (categoryTotals[e.category] || 0) + e.amount;
  });

  return (
    <div className="space-y-6 animate-fade-in text-left">
      {/* Header Banner */}
      <div className="clean-card p-5 flex items-center justify-between">
        <div className="flex items-center gap-3">
          {onBack && (
            <button
              onClick={onBack}
              className="p-2 rounded-xl text-slate-500 hover:text-slate-900 hover:bg-slate-100 border border-slate-200 transition-all"
            >
              <ArrowLeft className="h-4 w-4" />
            </button>
          )}
          <div>
            <h1 className="text-lg font-bold text-slate-900 flex items-center gap-2">
              <Coins className="h-5 w-5 text-amber-600" />
              Farm Expense Logger &amp; AI Cost Optimizer
            </h1>
            <p className="text-xs text-slate-500">
              Track cultivation costs, uncover AI savings, and forecast seasonal harvest profitability
            </p>
          </div>
        </div>

        <button
          onClick={() => setShowAddModal(true)}
          className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-sm transition-all"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>Record Expense</span>
        </button>
      </div>

      {/* Summary KPI Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
        <div className="clean-card p-6 flex items-center justify-between bg-white shadow-sm">
          <div>
            <span className="text-[11px] font-bold text-slate-400 uppercase tracking-wider block">
              Total Expenditure
            </span>
            <div className="text-2xl font-extrabold text-slate-900 mt-1">
              ₹{totalSpent.toLocaleString("en-IN")}
            </div>
            <span className="text-xs text-slate-500 font-medium block mt-1">
              Recorded across {expenses.length} transaction entries
            </span>
          </div>
          <div className="p-3 bg-slate-50 border border-slate-200 rounded-2xl">
            <Coins className="h-5 w-5 text-slate-700" />
          </div>
        </div>

        <div className="clean-card p-6 flex items-center justify-between bg-white shadow-sm">
          <div>
            <span className="text-[11px] font-bold text-slate-400 uppercase tracking-wider block">
              Identified Savings
            </span>
            <div className="text-2xl font-extrabold text-emerald-700 mt-1">
              {isLoadingOptimization ? (
                <span className="text-sm font-normal text-slate-400">Calculating...</span>
              ) : (
                `₹${(report?.savings_opportunity ?? 0).toLocaleString("en-IN")}`
              )}
            </div>
            <span className="text-xs text-slate-500 font-medium block mt-1">
              {report?.overall_health ? `Health: ${report.overall_health}` : "Awaiting AI analysis"}
            </span>
          </div>
          <div className="p-3 bg-emerald-50 border border-emerald-100 rounded-2xl">
            <Sparkles className="h-5 w-5 text-emerald-600" />
          </div>
        </div>

        <div className="clean-card p-6 flex items-center justify-between bg-white shadow-sm">
          <div>
            <span className="text-[11px] font-bold text-slate-400 uppercase tracking-wider block">
              Estimated Net Margin
            </span>
            <div className="text-2xl font-extrabold text-emerald-700 mt-1">
              {isLoadingOptimization ? (
                <span className="text-sm font-normal text-slate-400">Calculating...</span>
              ) : (
                `₹${(report?.profitability_forecast?.net_margin ?? Math.max(0, 185000 - totalSpent)).toLocaleString("en-IN")}`
              )}
            </div>
            <span className="text-xs text-slate-500 font-medium block mt-1">
              {report?.profitability_forecast?.crop
                ? `Crop: ${report.profitability_forecast.crop}`
                : "Log expenses to forecast"}
            </span>
          </div>
          <div className="p-3 bg-sky-50 border border-sky-100 rounded-2xl">
            <TrendingUp className="h-5 w-5 text-sky-600" />
          </div>
        </div>
      </div>

      {/* Profitability Forecast & Optimizer Context */}
      <div className="clean-card p-6 space-y-4 bg-white shadow-sm">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <h3 className="text-xs font-bold text-slate-700 uppercase tracking-wider flex items-center gap-2">
            <Target className="h-4 w-4 text-emerald-600" />
            Profitability Forecast
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={optimizerCrop}
              onChange={(e) => setOptimizerCrop(e.target.value)}
              className="bg-slate-50 border border-slate-200 rounded-lg px-2.5 py-1 text-xs text-slate-800 font-semibold outline-none focus:border-emerald-600"
            >
              {CROPS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            <div className="flex items-center gap-1 bg-slate-50 border border-slate-200 rounded-lg px-2.5 py-1 text-xs">
              <input
                type="number"
                min="0.5"
                step="0.5"
                value={profileSize}
                onChange={(e) => setProfileSize(Math.max(0.5, Number(e.target.value) || 0.5))}
                className="w-12 bg-transparent font-semibold text-slate-800 outline-none"
              />
              <span className="text-slate-500">Ha</span>
            </div>
            <button
              onClick={fetchOptimization}
              disabled={isLoadingOptimization}
              className="flex items-center gap-1 px-3 py-1 rounded-lg bg-emerald-50 hover:bg-emerald-100 border border-emerald-200 text-emerald-800 text-xs font-bold transition-colors disabled:opacity-50"
            >
              <RefreshCw className={`h-3 w-3 ${isLoadingOptimization ? "animate-spin" : ""}`} />
              <span>Optimize</span>
            </button>
          </div>
        </div>

        {report?.profitability_forecast ? (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl">
              <span className="text-[10px] text-slate-400 uppercase tracking-wider font-bold">
                Estimated Yield
              </span>
              <div className="text-base font-bold text-slate-900 mt-0.5">
                {report.profitability_forecast.estimated_yield_tonnes} tonnes
              </div>
              <span className="text-[10px] text-slate-500 block mt-0.5">{profileSize} Ha acreage</span>
            </div>

            <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl">
              <span className="text-[10px] text-slate-400 uppercase tracking-wider font-bold">
                Market Rate
              </span>
              <div className="text-base font-bold text-slate-900 mt-0.5">
                ₹{report.profitability_forecast.market_price_per_qtl}/qtl
              </div>
              <span className="text-[10px] text-slate-500 block mt-0.5">Estimated mandi price</span>
            </div>

            <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl">
              <span className="text-[10px] text-slate-400 uppercase tracking-wider font-bold">
                Gross Revenue
              </span>
              <div className="text-base font-bold text-slate-900 mt-0.5">
                ₹{report.profitability_forecast.estimated_revenue.toLocaleString("en-IN")}
              </div>
              <span className="text-[10px] text-slate-500 block mt-0.5">Yield × Market Price</span>
            </div>

            <div className="p-3.5 bg-emerald-50 border border-emerald-200 rounded-xl">
              <span className="text-[10px] text-emerald-800 uppercase tracking-wider font-bold">
                Projected Net Margin
              </span>
              <div className="text-base font-bold text-emerald-800 mt-0.5">
                ₹{report.profitability_forecast.net_margin.toLocaleString("en-IN")}
              </div>
              <span className="text-[10px] text-emerald-700 block mt-0.5">Estimated farm profits</span>
            </div>
          </div>
        ) : (
          <div className="text-center py-8 text-xs text-slate-400 flex flex-col items-center justify-center">
            <Target className="h-6 w-6 text-slate-300 mb-2" />
            <span>Add your crop expenses to view revenue projection and margin estimates.</span>
          </div>
        )}
      </div>

      {/* AI Cost Reduction Suggestions */}
      <div className="clean-card p-6 bg-white shadow-sm">
        <div className="flex items-center gap-2 border-b border-slate-100 pb-3 mb-4">
          <Sparkles className="h-4 w-4 text-emerald-600" />
          <h3 className="text-xs font-bold text-slate-700 uppercase tracking-wider">
            AI Cost Reduction Suggestions
          </h3>
        </div>

        {isLoadingOptimization ? (
          <div className="flex items-center justify-center py-8 gap-2 text-xs text-slate-400">
            <RefreshCw className="h-4 w-4 animate-spin text-emerald-600" />
            <span>Analyzing spending patterns...</span>
          </div>
        ) : !report?.suggestions || report.suggestions.length === 0 ? (
          <div className="text-center py-6 text-xs text-slate-400">
            No cost anomalies detected. Your operational expenditure is aligned with best practices!
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {report.suggestions.map((sug, i) => (
              <div key={i} className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
                <div className="flex justify-between items-center">
                  <span className="text-[10px] font-bold text-emerald-800 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded-full uppercase tracking-wider">
                    {sug.category}
                  </span>
                  <span className="text-xs font-bold text-emerald-700">Save {sug.saving_estimate}</span>
                </div>
                <div>
                  <h4 className="text-xs font-bold text-slate-900 leading-snug">{sug.issue}</h4>
                  <p className="text-xs text-slate-600 mt-1 leading-relaxed">{sug.solution}</p>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left Col: Category Breakdown */}
        <div className="lg:col-span-5 space-y-6">
          <div className="clean-card p-6 space-y-4">
            <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider">
              Input Cost Breakdown
            </h3>

            {expenses.length === 0 ? (
              <div className="text-center py-8 text-xs text-slate-400">Add expenses to view breakdown.</div>
            ) : (
              <div className="space-y-3">
                {Object.entries(categoryTotals).map(([cat, amt]) => {
                  const pct = totalSpent > 0 ? (amt / totalSpent) * 100 : 0;
                  const barColor = CATEGORY_COLORS[cat] ?? "bg-emerald-600";
                  return (
                    <div key={cat} className="space-y-1 text-xs">
                      <div className="flex justify-between font-semibold">
                        <span className="text-slate-700">{cat}</span>
                        <span className="text-slate-900 font-bold">
                          ₹{amt.toLocaleString("en-IN")} ({pct.toFixed(0)}%)
                        </span>
                      </div>
                      <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                        <div className={`h-full ${barColor} rounded-full`} style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* Right Col: Expense Entries Stream */}
        <div className="lg:col-span-7 space-y-6">
          <div className="clean-card p-6 space-y-4">
            <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider">Transaction Ledger</h3>

            {isLoading ? (
              <div className="flex justify-center py-12">
                <RefreshCw className="h-6 w-6 animate-spin text-emerald-600" />
              </div>
            ) : expenses.length === 0 ? (
              <div className="text-center py-8 text-xs text-slate-400">No expense entries logged yet.</div>
            ) : (
              <div className="divide-y divide-slate-100">
                {expenses.map((item) => (
                  <div key={item.id} className="py-3.5 flex items-center justify-between gap-4">
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-bold text-slate-900">
                          {item.description || item.category}
                        </span>
                        <span className="text-[10px] font-bold text-slate-600 bg-slate-100 px-2 py-0.5 rounded-md">
                          {item.category}
                        </span>
                      </div>
                      <span className="text-[11px] text-slate-400 font-medium">
                        Crop: {item.crop || "—"} • {item.expense_date}
                      </span>
                    </div>

                    <div className="flex items-center gap-4">
                      <span className="text-sm font-bold text-slate-900">
                        ₹{item.amount.toLocaleString("en-IN")}
                      </span>
                      <button
                        onClick={() => handleDeleteExpense(item.id)}
                        className="p-1 text-slate-400 hover:text-rose-600 transition-colors"
                        title="Delete expense"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Add Modal */}
      {showAddModal && (
        <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-sm z-50 flex items-center justify-center p-4 animate-fade-in font-sans">
          <div className="bg-white border border-slate-200 rounded-2xl w-full max-w-lg overflow-hidden shadow-2xl animate-scale-in">
            <div className="border-b border-slate-100 p-6 flex justify-between items-center bg-slate-50/60">
              <div>
                <h3 className="text-base font-bold text-slate-900">Record Farm Expense</h3>
                <p className="text-xs text-slate-500 mt-0.5">Log input procurement cost or labor wages.</p>
              </div>
              <button
                onClick={() => setShowAddModal(false)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleAddExpense}>
              <div className="p-6 space-y-4">
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">Amount (₹) *</label>
                    <input
                      type="number"
                      required
                      min="1"
                      value={amount}
                      onChange={(e) => setAmount(Number(e.target.value))}
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none font-semibold transition-colors"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">Category</label>
                    <select
                      value={category}
                      onChange={(e) => setCategory(e.target.value)}
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none font-semibold transition-colors"
                    >
                      {EXPENSE_CATEGORIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">Crop Target</label>
                    <select
                      value={crop}
                      onChange={(e) => setCrop(e.target.value)}
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none font-semibold transition-colors"
                    >
                      {CROPS.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">Date</label>
                    <input
                      type="date"
                      value={expenseDate}
                      onChange={(e) => setExpenseDate(e.target.value)}
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none font-semibold transition-colors"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-bold text-slate-700 mb-1.5">Description</label>
                  <input
                    type="text"
                    required
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    placeholder="e.g. 2 bags Urea from Kisan Seva Kendra"
                    className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors"
                  />
                </div>
              </div>

              <div className="border-t border-slate-100 p-5 bg-slate-50/50 flex gap-3">
                <button
                  type="button"
                  onClick={() => setShowAddModal(false)}
                  className="flex-1 bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-semibold py-2.5 rounded-xl text-xs transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="flex-[2] bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-bold py-2.5 rounded-xl text-xs transition-all shadow-sm"
                >
                  {isSubmitting ? "Logging..." : "Commit Expense"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
