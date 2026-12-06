"use client";

import React, { useState, useEffect, useCallback } from "react";
import api from "../../lib/api";
import { useAuthStore } from "../../store/authStore";
import { useToastStore } from "../../store/toastStore";
import {
  ArrowLeft,
  Coins,
  Search,
  ChevronRight,
  CheckCircle2,
  X,
  FileText,
  TrendingUp,
  Sliders,
  AlertCircle,
  RefreshCw,
  ExternalLink,
  Phone,
  ShieldCheck,
} from "lucide-react";

interface CriterionMatch {
  criterion: string;
  value: string;
  status: string;
}

interface SchemeRecommendation {
  id: string;
  name: string;
  agency: string;
  category: string;
  scope: string;
  description: string;
  benefits: string;
  documents: string[];
  helpline: string;
  portal_url: string;
  checklist?: CriterionMatch[];
  match_score?: number;
}

interface SchemesModuleProps {
  onBack?: () => void;
}

const CATEGORIES = [
  "All",
  "Financial Assistance",
  "Crop Insurance",
  "Inputs & Machinery",
  "Irrigation & Soil",
];

const STATES = [
  "Andhra Pradesh",
  "Arunachal Pradesh",
  "Assam",
  "Bihar",
  "Chhattisgarh",
  "Goa",
  "Gujarat",
  "Haryana",
  "Himachal Pradesh",
  "Jharkhand",
  "Karnataka",
  "Kerala",
  "Madhya Pradesh",
  "Maharashtra",
  "Manipur",
  "Meghalaya",
  "Mizoram",
  "Nagaland",
  "Odisha",
  "Punjab",
  "Rajasthan",
  "Sikkim",
  "Tamil Nadu",
  "Telangana",
  "Tripura",
  "Uttar Pradesh",
  "Uttarakhand",
  "West Bengal",
];

const AVAILABLE_CROPS = [
  "Rice",
  "Wheat",
  "Corn",
  "Barley",
  "Millet",
  "Sorghum",
  "Oats",
  "Chickpeas (Gram)",
  "Lentils (Masoor)",
  "Pigeon Peas (Tur)",
  "Mung Beans",
  "Tomato",
  "Potato",
  "Onion",
  "Garlic",
  "Ginger",
  "Chilli",
  "Cabbage",
  "Cauliflower",
  "Okra (Bhindi)",
  "Brinjal",
  "Apple",
  "Mango",
  "Banana",
  "Guava",
  "Orange",
  "Pomegranate",
  "Grapes",
  "Papaya",
  "Cotton",
  "Sugarcane",
  "Tea",
  "Coffee",
  "Rubber",
  "Tobacco",
  "Mustard",
  "Soybean",
  "Groundnut",
  "Sunflower",
  "Sesame",
  "Oil Palm",
];

const FALLBACK_SCHEMES: SchemeRecommendation[] = [
  {
    id: "pm-kisan",
    name: "PM-KISAN Samman Nidhi",
    agency: "Ministry of Agriculture & Farmers Welfare",
    category: "Financial Assistance",
    scope: "National",
    description:
      "Direct income support of ₹6,000 per year in three equal installments to all landholding farmer families.",
    benefits: "₹6,000 / year direct cash transfer via DBT",
    documents: ["Aadhaar Card", "Landholding Records (Khatauni)", "Bank Account Passbook"],
    helpline: "155261 / 011-24300606",
    portal_url: "https://pmkisan.gov.in",
    checklist: [{ criterion: "Land Ownership", value: "Verified", status: "matches" }],
    match_score: 98,
  },
  {
    id: "pmfby",
    name: "Pradhan Mantri Fasal Bima Yojana (PMFBY)",
    agency: "Govt of India",
    category: "Crop Insurance",
    scope: "National",
    description:
      "Comprehensive risk insurance for crop loss due to non-preventable natural risks from pre-sowing to post-harvest.",
    benefits: "Up to 100% sum insured against natural pestilence, flood, drought",
    documents: ["Land Possession Certificate", "Sowing Certificate / Declaration", "Aadhaar Card"],
    helpline: "1800-180-1551",
    portal_url: "https://pmfby.gov.in",
    checklist: [{ criterion: "Notified Crop Area", value: "Verified", status: "matches" }],
    match_score: 95,
  },
  {
    id: "pmksy",
    name: "Pradhan Mantri Krishi Sinchayee Yojana (Micro-Irrigation)",
    agency: "National Micro Irrigation Mission",
    category: "Irrigation & Soil",
    scope: "National",
    description:
      "Financial subsidy up to 55% for small/marginal farmers installing Drip and Sprinkler irrigation systems.",
    benefits: "45% to 55% direct subsidy on micro-irrigation hardware",
    documents: ["Water Source Proof", "Electricity Connection / Solar", "Land Records"],
    helpline: "011-23381012",
    portal_url: "https://pmksy.gov.in",
    checklist: [{ criterion: "Farm Size", value: "Marginal (<2 Ha)", status: "matches" }],
    match_score: 90,
  },
];

export default function SchemesModule({ onBack }: SchemesModuleProps) {
  const { user } = useAuthStore();
  const { showToast } = useToastStore();

  // Tab & Filter states
  const [activeTab, setActiveTab] = useState<"recommendations" | "catalog">("recommendations");
  const [farmSize, setFarmSize] = useState<number>(1.5);
  const [selectedCrops, setSelectedCrops] = useState<string[]>([]);
  const [selectedState, setSelectedState] = useState<string>("");
  const [selectedCategory, setSelectedCategory] = useState("All");
  const [searchQuery, setSearchQuery] = useState<string>("");

  // Data states
  const [recommendations, setRecommendations] = useState<SchemeRecommendation[]>([]);
  const [catalog, setCatalog] = useState<SchemeRecommendation[]>([]);
  const [selectedScheme, setSelectedScheme] = useState<SchemeRecommendation | null>(null);
  const [appliedSchemes, setAppliedSchemes] = useState<Record<string, string>>({});
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Pre-populate state, farm size, and crops from user profile & localStorage farms
  useEffect(() => {
    if (user?.state) {
      setSelectedState(user.state);
    }

    if (user?.email) {
      try {
        const stored = localStorage.getItem(`agrinexus_farms_${user.email}`);
        if (stored) {
          const farms = JSON.parse(stored);
          if (Array.isArray(farms) && farms.length > 0) {
            let totalHa = 0;
            const cropsFound: string[] = [];
            for (const f of farms) {
              if (f.area_hectares) totalHa += Number(f.area_hectares);
              if (f.current_crop && !cropsFound.includes(f.current_crop)) {
                cropsFound.push(f.current_crop);
              }
            }
            if (totalHa > 0) setFarmSize(Math.min(Math.max(Number(totalHa.toFixed(1)), 0.5), 10.0));
            if (cropsFound.length > 0) setSelectedCrops(cropsFound);
          }
        }
      } catch (e) {
        console.error("Local storage farm parsing error inside schemes:", e);
      }
    }
  }, [user]);

  const fetchRecommendations = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const payload = {
        state: selectedState || undefined,
        land_size_ha: farmSize,
        crops: selectedCrops.length > 0 ? selectedCrops : undefined,
      };
      const res = await api.post("/api/v1/schemes/recommend", payload);
      const list = Array.isArray(res.data)
        ? res.data
        : res.data?.recommendations || res.data?.schemes || [];
      setRecommendations(list);
    } catch {
      setError("Failed to calculate scheme eligibility. Showing fallback central schemes.");
      setRecommendations(FALLBACK_SCHEMES);
    } finally {
      setIsLoading(false);
    }
  }, [selectedState, farmSize, selectedCrops]);

  const fetchCatalog = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const res = await api.get("/api/v1/schemes/catalog", {
        params: {
          search: searchQuery || undefined,
          state: selectedState || undefined,
        },
      });
      const list = Array.isArray(res.data)
        ? res.data
        : res.data?.schemes || res.data?.recommendations || [];
      setCatalog(list);
    } catch {
      setCatalog(FALLBACK_SCHEMES);
    } finally {
      setIsLoading(false);
    }
  }, [searchQuery, selectedState]);

  useEffect(() => {
    if (activeTab === "recommendations") {
      fetchRecommendations();
    } else {
      fetchCatalog();
    }
  }, [activeTab, fetchRecommendations, fetchCatalog]);

  const toggleCropSelection = (crop: string) => {
    setSelectedCrops((prev) =>
      prev.includes(crop) ? prev.filter((c) => c !== crop) : [...prev, crop]
    );
  };

  const handleApplyScheme = (schemeId: string) => {
    setAppliedSchemes((prev) => ({
      ...prev,
      [schemeId]: "Application recorded",
    }));
    showToast("Scheme bookmarked to operator profile.", "success");
  };

  const safeCatalog = Array.isArray(catalog) ? catalog : [];
  const filteredCatalog = safeCatalog.filter((s) => {
    if (selectedCategory === "All") return true;
    return (s.category || "").toLowerCase().includes(selectedCategory.toLowerCase());
  });

  return (
    <div className="space-y-6 animate-fade-in text-left">
      {/* Header Banner */}
      <div className="clean-card p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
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
              <ShieldCheck className="h-5 w-5 text-purple-600" />
              Government Subsidies &amp; Eligibility Engine
            </h1>
            <p className="text-xs text-slate-500">
              Match central and state agricultural schemes to your farm profile or browse the full directory
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center bg-slate-100 rounded-xl p-1 gap-1 border border-slate-200">
            <button
              onClick={() => setActiveTab("recommendations")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                activeTab === "recommendations"
                  ? "bg-white text-emerald-800 shadow-sm"
                  : "text-slate-500 hover:text-slate-900"
              }`}
            >
              Matched Subsidies
            </button>
            <button
              onClick={() => setActiveTab("catalog")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                activeTab === "catalog"
                  ? "bg-white text-emerald-800 shadow-sm"
                  : "text-slate-500 hover:text-slate-900"
              }`}
            >
              Complete Directory
            </button>
          </div>

          <button
            onClick={() => (activeTab === "recommendations" ? fetchRecommendations() : fetchCatalog())}
            className="p-2 border border-slate-200 hover:bg-slate-100 rounded-xl text-slate-600 transition-colors"
            title="Refresh schemes"
          >
            <RefreshCw className={`h-4 w-4 ${isLoading ? "animate-spin text-emerald-600" : ""}`} />
          </button>
        </div>
      </div>

      {activeTab === "recommendations" ? (
        /* Tailored Subsidies Tab */
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Filter Panel (Left) */}
          <div className="lg:col-span-4 flex flex-col gap-6">
            <div className="clean-card p-6 bg-white shadow-sm">
              <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-5 flex items-center gap-2">
                <Sliders className="h-4 w-4 text-emerald-600" />
                Eligibility Criteria
              </h3>

              <div className="space-y-5">
                {/* Location State */}
                <div>
                  <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider mb-1.5">
                    State / Region
                  </label>
                  <select
                    value={selectedState}
                    onChange={(e) => setSelectedState(e.target.value)}
                    className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl py-2.5 px-3 text-xs text-slate-900 outline-none transition-all"
                  >
                    <option value="">All States (Central Schemes)</option>
                    {STATES.map((st) => (
                      <option key={st} value={st}>
                        {st}
                      </option>
                    ))}
                  </select>
                </div>

                {/* Land Size */}
                <div>
                  <div className="flex items-center justify-between mb-1.5">
                    <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider">
                      Total Landholding
                    </label>
                    <span className="text-xs font-bold text-emerald-700">{farmSize} Hectares</span>
                  </div>
                  <input
                    type="range"
                    min="0.5"
                    max="10.0"
                    step="0.5"
                    value={farmSize}
                    onChange={(e) => setFarmSize(parseFloat(e.target.value))}
                    className="w-full h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer accent-emerald-600"
                  />
                  <div className="flex justify-between text-[10px] text-slate-400 mt-1 font-medium">
                    <span>0.5 Ha</span>
                    <span>5.0 Ha</span>
                    <span>10.0 Ha</span>
                  </div>
                </div>

                {/* Cultivated Crops */}
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <label className="block text-xs font-semibold text-slate-700 uppercase tracking-wider">
                      Target Crops
                    </label>
                    {selectedCrops.length > 0 && (
                      <button
                        onClick={() => setSelectedCrops([])}
                        className="text-[10px] font-bold text-emerald-700 hover:underline"
                      >
                        Clear ({selectedCrops.length})
                      </button>
                    )}
                  </div>
                  <div className="flex flex-wrap gap-1.5 max-h-48 overflow-y-auto p-1">
                    {AVAILABLE_CROPS.map((crop) => {
                      const selected = selectedCrops.includes(crop);
                      return (
                        <button
                          key={crop}
                          type="button"
                          onClick={() => toggleCropSelection(crop)}
                          className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-all ${
                            selected
                              ? "bg-emerald-50 border-emerald-300 text-emerald-800 font-semibold"
                              : "border-slate-200 text-slate-600 hover:border-slate-300 bg-white"
                          }`}
                        >
                          {crop}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Recommendations List (Right) */}
          <div className="lg:col-span-8 flex flex-col gap-4">
            {error && (
              <div className="bg-amber-50 border border-amber-200 text-amber-800 p-4 rounded-2xl text-xs flex items-start gap-2.5">
                <AlertCircle className="h-4 w-4 flex-shrink-0 mt-0.5 text-amber-600" />
                <span>{error}</span>
              </div>
            )}

            {isLoading ? (
              <div className="flex flex-col items-center justify-center py-20 text-slate-400 gap-3">
                <RefreshCw className="h-6 w-6 text-emerald-600 animate-spin" />
                <span className="text-xs font-semibold">Matching agricultural schemes...</span>
              </div>
            ) : recommendations.length === 0 ? (
              <div className="clean-card p-12 text-center flex flex-col items-center justify-center min-h-[280px] bg-white shadow-sm">
                <Coins className="h-8 w-8 text-slate-400 mb-3" />
                <h3 className="font-bold text-slate-800 text-sm mb-1">No Matching Schemes Found</h3>
                <p className="text-xs text-slate-500 max-w-xs leading-relaxed">
                  Try adjusting your crop filters or state location to search broader agricultural categories.
                </p>
              </div>
            ) : (
              recommendations.map((rec) => (
                <div
                  key={rec.id}
                  className="clean-card clean-card-hover p-6 flex flex-col md:flex-row justify-between gap-6 bg-white shadow-sm"
                >
                  <div className="flex-1 space-y-3">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-[10px] uppercase font-bold tracking-wider px-2 py-0.5 rounded bg-emerald-50 border border-emerald-200 text-emerald-800">
                        {rec.category}
                      </span>
                      <span
                        className={`text-[10px] uppercase font-bold tracking-wider px-2 py-0.5 rounded border ${
                          rec.scope === "State"
                            ? "bg-amber-50 border-amber-200 text-amber-800"
                            : "bg-blue-50 border-blue-200 text-blue-800"
                        }`}
                      >
                        {rec.scope === "State" ? "State Scheme" : "Central Scheme"}
                      </span>
                      <span className="text-xs text-slate-400">{rec.agency}</span>
                    </div>

                    <div>
                      <h3 className="text-base font-bold text-slate-900 mb-1">{rec.name}</h3>
                      <p className="text-slate-600 text-xs leading-relaxed max-w-2xl">{rec.description}</p>
                    </div>

                    {rec.checklist && rec.checklist.length > 0 && (
                      <div className="pt-2 flex flex-wrap gap-x-4 gap-y-1.5 border-t border-slate-100">
                        {rec.checklist.map((c, idx) => (
                          <div key={idx} className="flex items-center gap-1.5 text-xs">
                            {c.status === "matches" || c.status === "eligible" ? (
                              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                            ) : (
                              <AlertCircle className="h-3.5 w-3.5 text-rose-500" />
                            )}
                            <span className="text-slate-500">{c.criterion}:</span>
                            <span className="text-slate-800 font-medium">{c.value}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Actions */}
                  <div className="flex flex-col justify-between items-end gap-3 min-w-[150px] border-t md:border-t-0 border-slate-100 pt-3 md:pt-0">
                    {rec.match_score !== undefined && (
                      <div className="text-right">
                        <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-0.5">
                          Match Score
                        </div>
                        <div className="text-base font-bold text-emerald-700">{rec.match_score}% Match</div>
                      </div>
                    )}

                    <div className="w-full space-y-2">
                      {rec.portal_url && (
                        <a
                          href={rec.portal_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="w-full bg-emerald-50 hover:bg-emerald-100 border border-emerald-200 text-emerald-800 font-semibold py-2 rounded-xl text-xs flex items-center justify-center gap-1 transition-all"
                        >
                          Official Portal
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                      <button
                        onClick={() => setSelectedScheme(rec)}
                        className="w-full bg-slate-50 hover:bg-slate-100 border border-slate-200 text-slate-700 font-semibold py-2 rounded-xl text-xs flex items-center justify-center gap-1 transition-all"
                      >
                        Requirements
                        <ChevronRight className="h-3.5 w-3.5" />
                      </button>

                      <button
                        onClick={() => handleApplyScheme(rec.id)}
                        className={`w-full font-semibold py-2 rounded-xl text-xs transition-all flex items-center justify-center gap-1 ${
                          appliedSchemes[rec.id]
                            ? "bg-emerald-100 border border-emerald-300 text-emerald-800"
                            : "bg-white border border-slate-200 hover:bg-slate-50 text-slate-700"
                        }`}
                        disabled={!!appliedSchemes[rec.id]}
                      >
                        {appliedSchemes[rec.id] ? (
                          <>
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            Saved
                          </>
                        ) : (
                          "Save to Profile"
                        )}
                      </button>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      ) : (
        /* Catalog Tab */
        <div className="space-y-5">
          {/* Search + Category Filter Row */}
          <div className="flex flex-col md:flex-row gap-3 md:items-center justify-between">
            <div className="clean-card p-3 flex items-center gap-3 bg-white w-full md:max-w-md shadow-sm">
              <Search className="h-4 w-4 text-slate-400 ml-1" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search subsidies by name, agency, or crop..."
                className="w-full bg-transparent text-xs text-slate-900 placeholder-slate-400 outline-none"
              />
            </div>

            <div className="flex gap-2 overflow-x-auto pb-1">
              {CATEGORIES.map((cat) => (
                <button
                  key={cat}
                  onClick={() => setSelectedCategory(cat)}
                  className={`px-3.5 py-2 rounded-xl text-xs font-semibold whitespace-nowrap transition-all border ${
                    selectedCategory === cat
                      ? "bg-purple-50 border-purple-300 text-purple-900 shadow-sm"
                      : "bg-white border-slate-200 text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  {cat}
                </button>
              ))}
            </div>
          </div>

          {/* Schemes Grid */}
          {isLoading ? (
            <div className="flex justify-center py-24">
              <RefreshCw className="h-8 w-8 animate-spin text-emerald-600" />
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
              {filteredCatalog.map((scheme) => (
                <div
                  key={scheme.id}
                  className="clean-card clean-card-hover p-6 flex flex-col justify-between space-y-4 bg-white shadow-sm"
                >
                  <div className="space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <span className="text-[10px] font-bold text-purple-700 bg-purple-50 px-2.5 py-0.5 rounded-full border border-purple-200 uppercase">
                        {scheme.category}
                      </span>
                      <span
                        className={`text-[10px] uppercase font-bold tracking-wider px-2 py-0.5 rounded border ${
                          scheme.scope === "State"
                            ? "bg-amber-50 border-amber-200 text-amber-800"
                            : "bg-slate-100 border-slate-200 text-slate-600"
                        }`}
                      >
                        {scheme.scope === "State" ? "State" : "Central"}
                      </span>
                    </div>

                    <div>
                      <h3 className="font-bold text-base text-slate-900 leading-snug">{scheme.name}</h3>
                      <span className="text-[11px] text-slate-400 block mt-0.5">{scheme.agency}</span>
                      <p className="text-xs text-slate-600 mt-2 line-clamp-3 leading-relaxed">
                        {scheme.description}
                      </p>
                    </div>

                    {scheme.benefits && (
                      <div className="p-3 bg-slate-50 border border-slate-200 rounded-xl space-y-1">
                        <span className="text-[10px] font-bold text-slate-500 uppercase tracking-wider block">
                          Key Benefit
                        </span>
                        <span className="text-xs font-bold text-emerald-800 block">{scheme.benefits}</span>
                      </div>
                    )}
                  </div>

                  <div className="pt-3 border-t border-slate-100 flex items-center justify-between gap-2">
                    <button
                      onClick={() => setSelectedScheme(scheme)}
                      className="flex-1 py-2 bg-purple-50 hover:bg-purple-100 text-purple-900 border border-purple-200 rounded-xl text-xs font-bold transition-colors"
                    >
                      View Requirements
                    </button>
                    <button
                      onClick={() => handleApplyScheme(scheme.id)}
                      className={`px-3 py-2 rounded-xl text-xs font-semibold transition-all ${
                        appliedSchemes[scheme.id]
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-emerald-600 hover:bg-emerald-700 text-white"
                      }`}
                      disabled={!!appliedSchemes[scheme.id]}
                    >
                      {appliedSchemes[scheme.id] ? "Saved" : "Save"}
                    </button>
                    {scheme.portal_url && (
                      <a
                        href={scheme.portal_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="p-2 border border-slate-200 hover:bg-slate-100 rounded-xl text-slate-600 transition-colors"
                        title="Open Official Portal"
                      >
                        <ExternalLink className="h-4 w-4" />
                      </a>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Scheme Detail Modal */}
      {selectedScheme && (
        <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-sm z-50 flex items-center justify-center p-4 animate-fade-in font-sans">
          <div className="bg-white border border-slate-200 rounded-2xl w-full max-w-2xl overflow-hidden shadow-2xl animate-scale-in">
            <div className="border-b border-slate-100 p-6 flex justify-between items-start bg-slate-50/60">
              <div>
                <span className="text-[10px] font-bold text-purple-700 bg-purple-50 border border-purple-200 px-2 py-0.5 rounded uppercase inline-block mb-1.5">
                  {selectedScheme.category}
                </span>
                <h3 className="text-lg font-bold text-slate-900">{selectedScheme.name}</h3>
                <p className="text-xs text-slate-500 mt-0.5">{selectedScheme.agency}</p>
              </div>
              <button
                onClick={() => setSelectedScheme(null)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="p-6 space-y-5 max-h-[60vh] overflow-y-auto text-xs leading-relaxed text-slate-700">
              <div>
                <h4 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-1.5">
                  Description
                </h4>
                <p className="text-slate-700">{selectedScheme.description}</p>
              </div>

              {selectedScheme.benefits && (
                <div className="p-4 rounded-xl bg-emerald-50/60 border border-emerald-100 flex gap-3">
                  <TrendingUp className="h-5 w-5 text-emerald-700 flex-shrink-0 mt-0.5" />
                  <div>
                    <h4 className="text-xs font-bold text-emerald-900 uppercase tracking-wider mb-1">
                      Financial &amp; Support Benefits
                    </h4>
                    <p className="text-emerald-800 font-semibold">{selectedScheme.benefits}</p>
                  </div>
                </div>
              )}

              {(selectedScheme.helpline || selectedScheme.portal_url) && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {selectedScheme.helpline && (
                    <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 flex items-start gap-2.5">
                      <Phone className="h-4 w-4 text-slate-500 flex-shrink-0 mt-0.5" />
                      <div>
                        <div className="text-[10px] font-bold text-slate-400 uppercase tracking-wider mb-0.5">
                          Helpline
                        </div>
                        <div className="text-xs text-slate-800 font-semibold">{selectedScheme.helpline}</div>
                      </div>
                    </div>
                  )}
                  {selectedScheme.portal_url && (
                    <a
                      href={selectedScheme.portal_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="p-3.5 rounded-xl bg-emerald-50/50 border border-emerald-200 flex items-center gap-2.5 hover:bg-emerald-50 transition-all group"
                    >
                      <ExternalLink className="h-4 w-4 text-emerald-700 flex-shrink-0" />
                      <div>
                        <div className="text-[10px] font-bold text-emerald-800 uppercase tracking-wider mb-0.5">
                          Official Portal
                        </div>
                        <div className="text-xs text-emerald-900 font-semibold group-hover:underline truncate max-w-[160px]">
                          {selectedScheme.portal_url.replace(/https?:\/\//, "")}
                        </div>
                      </div>
                    </a>
                  )}
                </div>
              )}

              {selectedScheme.documents && selectedScheme.documents.length > 0 && (
                <div>
                  <h4 className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-2">
                    Required Documents
                  </h4>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {selectedScheme.documents.map((doc, idx) => (
                      <div
                        key={idx}
                        className="p-2.5 rounded-lg bg-slate-50 border border-slate-200 flex items-center gap-2"
                      >
                        <FileText className="h-3.5 w-3.5 text-slate-400 flex-shrink-0" />
                        <span className="text-xs text-slate-700 font-medium">{doc}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="border-t border-slate-100 p-4 bg-slate-50 flex gap-3">
              <button
                onClick={() => setSelectedScheme(null)}
                className="flex-1 bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-semibold py-2.5 rounded-xl text-xs transition-colors"
              >
                Close
              </button>
              {selectedScheme.portal_url && (
                <a
                  href={selectedScheme.portal_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex-[2] bg-emerald-600 hover:bg-emerald-700 text-white font-bold py-2.5 rounded-xl text-xs transition-all flex items-center justify-center gap-1.5 shadow-sm"
                >
                  <span>Apply on Official Portal</span>
                  <ExternalLink className="h-4 w-4" />
                </a>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
