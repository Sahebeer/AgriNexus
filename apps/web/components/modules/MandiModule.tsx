"use client";

import React, { useState, useEffect, useCallback } from "react";
import api from "../../lib/api";
import { useAuthStore } from "../../store/authStore";
import { useToastStore } from "../../store/toastStore";
import {
  ArrowLeft,
  Store,
  MapPin,
  Phone,
  Plus,
  Trash2,
  RefreshCw,
  Search,
  CheckCircle2,
  X,
  Sparkles,
} from "lucide-react";
import CropTypeSelector from "../common/CropTypeSelector";
import { getCropTypeLabel } from "../../lib/cropTypes";

interface Listing {
  id: number;
  user_id: number;
  crop: string;
  crop_type_id?: string | null;
  quantity: number;
  unit: string;
  price_per_unit: number;
  location: string;
  contact_number: string;
  listing_type: string;
  status: string;
  description: string;
  created_at: string;
}

interface PriceMandi {
  name: string;
  price: number;
  volume_tons: number;
}

interface CropPriceData {
  crop: string;
  msp: number;
  average_price: number;
  high_price: number;
  low_price: number;
  change_percent: number;
  mandis: PriceMandi[];
  history_7d: number[];
}

interface DemandIndex {
  crop: string;
  demand_ratio: number;
  status: string;
}

interface SellingRecommendation {
  crop: string;
  best_mandi: string;
  premium_percent: number;
  best_time_to_sell: string;
}

interface AnalyticsData {
  demand_index: DemandIndex[];
  selling_recommendations: SellingRecommendation[];
}

interface MandiModuleProps {
  onBack?: () => void;
}

export default function MandiModule({ onBack }: MandiModuleProps) {
  const { user } = useAuthStore();
  const { showToast } = useToastStore();

  const [viewMode, setViewMode] = useState<"marketplace" | "my_listings" | "analytics">("marketplace");
  const [activeTab, setActiveTab] = useState<"seller" | "buyer">("seller");
  const [listings, setListings] = useState<Listing[]>([]);
  const [myListings, setMyListings] = useState<Listing[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [searchCrop, setSearchCrop] = useState("");
  const [showCreateModal, setShowCreateModal] = useState(false);

  // Analytics states
  const [analytics, setAnalytics] = useState<AnalyticsData | null>(null);
  const [marketPrices, setMarketPrices] = useState<CropPriceData[]>([]);
  const [activePriceCrop, setActivePriceCrop] = useState<CropPriceData | null>(null);
  const [isLoadingAnalytics, setIsLoadingAnalytics] = useState(false);

  // New listing fields
  const [formListingType, setFormListingType] = useState<"seller" | "buyer">("seller");
  const [formCrop, setFormCrop] = useState("Wheat");
  const [formCropTypeId, setFormCropTypeId] = useState<string | null>(null);
  const [formQuantity, setFormQuantity] = useState(10);
  const [formUnit, setFormUnit] = useState("Quintal");
  const [formPrice, setFormPrice] = useState(2400);
  const [formLocation, setFormLocation] = useState("Ludhiana, Punjab");
  const [formContact, setFormContact] = useState(user?.phone_number || "");
  const [formDescription, setFormDescription] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  const fetchListings = useCallback(async () => {
    setIsLoading(true);
    try {
      const res = await api.get("/api/v1/mandi/listings");
      setListings(res.data);
    } catch {
      showToast("Unable to refresh trade listings", "error");
    } finally {
      setIsLoading(false);
    }
  }, [showToast]);

  const fetchMyListings = useCallback(async () => {
    try {
      const res = await api.get("/api/v1/mandi/listings/me");
      setMyListings(res.data);
    } catch {
      // Ignore silently when unauthenticated
    }
  }, []);

  const fetchAnalytics = useCallback(async () => {
    setIsLoadingAnalytics(true);
    try {
      const [analyticsRes, pricesRes] = await Promise.all([
        api.get("/api/v1/mandi/analytics"),
        api.get("/api/v1/prices/market"),
      ]);
      setAnalytics(analyticsRes.data);
      const pricesList = Array.isArray(pricesRes.data) ? pricesRes.data : [];
      setMarketPrices(pricesList);
      if (pricesList.length > 0) {
        setActivePriceCrop((prev) => prev ?? pricesList[0]);
      }
    } catch {
      showToast("Failed to load price intelligence", "error");
    } finally {
      setIsLoadingAnalytics(false);
    }
  }, [showToast]);

  useEffect(() => {
    fetchListings();
    fetchMyListings();
  }, [fetchListings, fetchMyListings]);

  useEffect(() => {
    if (viewMode === "analytics" && !analytics) {
      fetchAnalytics();
    }
  }, [viewMode, analytics, fetchAnalytics]);

  const openCreateModal = () => {
    setFormListingType(activeTab);
    setShowCreateModal(true);
  };

  const handleCreateListing = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    try {
      await api.post("/api/v1/mandi/listings", {
        crop: formCrop,
        crop_type_id: formCropTypeId || undefined,
        quantity: formQuantity,
        unit: formUnit,
        price_per_unit: formPrice,
        location: formLocation,
        contact_number: formContact,
        listing_type: formListingType,
        description: formDescription,
      });
      showToast("Marketplace listing published!", "success");
      setFormCropTypeId(null);
      setFormDescription("");
      setShowCreateModal(false);
      fetchListings();
      fetchMyListings();
    } catch {
      showToast("Failed to publish listing", "error");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleCompleteListing = async (id: number) => {
    try {
      await api.patch(`/api/v1/mandi/listings/${id}`, { status: "completed" });
      showToast("Listing marked as completed", "success");
      fetchListings();
      fetchMyListings();
    } catch {
      showToast("Failed to update listing status", "error");
    }
  };

  const handleDeleteListing = async (id: number) => {
    if (!confirm("Are you sure you want to delete this listing?")) return;
    try {
      await api.delete(`/api/v1/mandi/listings/${id}`);
      showToast("Listing deleted", "success");
      fetchListings();
      fetchMyListings();
    } catch {
      showToast("Failed to delete listing", "error");
    }
  };

  const filteredListings = listings.filter((item) => {
    const matchesTab = item.listing_type === activeTab;
    const matchesCrop = searchCrop
      ? item.crop.toLowerCase().includes(searchCrop.toLowerCase()) ||
        item.location.toLowerCase().includes(searchCrop.toLowerCase())
      : true;
    return matchesTab && matchesCrop;
  });

  return (
    <div className="space-y-6 animate-fade-in text-left">
      {/* Header Banner */}
      <div className="clean-card p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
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
              <Store className="h-5 w-5 text-emerald-600" />
              Mandi Marketplace &amp; Trading Floor
            </h1>
            <p className="text-xs text-slate-500">
              Direct APMC farmer-to-buyer trade exchange, personal lot management, and price intelligence
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center bg-slate-100 rounded-xl p-1 gap-1 border border-slate-200">
            <button
              onClick={() => setViewMode("marketplace")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                viewMode === "marketplace"
                  ? "bg-white text-slate-900 shadow-sm"
                  : "text-slate-500 hover:text-slate-900"
              }`}
            >
              Trading Floor
            </button>
            <button
              onClick={() => setViewMode("my_listings")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                viewMode === "my_listings"
                  ? "bg-white text-slate-900 shadow-sm"
                  : "text-slate-500 hover:text-slate-900"
              }`}
            >
              My Listings ({myListings.length})
            </button>
            <button
              onClick={() => setViewMode("analytics")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${
                viewMode === "analytics"
                  ? "bg-white text-slate-900 shadow-sm"
                  : "text-slate-500 hover:text-slate-900"
              }`}
            >
              Price Analytics
            </button>
          </div>

          <button
            onClick={openCreateModal}
            className="flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-sm transition-all"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Post Lot</span>
          </button>
        </div>
      </div>

      {/* ─── VIEW 1: TRADING FLOOR ────────────────────────────────────────────── */}
      {viewMode === "marketplace" && (
        <>
          {/* Tabs & Search Bar */}
          <div className="clean-card p-4 flex flex-col md:flex-row justify-between items-center gap-4">
            <div className="flex bg-slate-100 p-1 rounded-xl border border-slate-200 w-full md:w-auto">
              <button
                onClick={() => setActiveTab("seller")}
                className={`flex-1 md:flex-initial px-4 py-1.5 rounded-lg text-xs font-bold transition-all ${
                  activeTab === "seller"
                    ? "bg-white text-emerald-950 shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Farmer Lots for Sale ({listings.filter((l) => l.listing_type === "seller").length})
              </button>
              <button
                onClick={() => setActiveTab("buyer")}
                className={`flex-1 md:flex-initial px-4 py-1.5 rounded-lg text-xs font-bold transition-all ${
                  activeTab === "buyer"
                    ? "bg-white text-emerald-950 shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Buyer Purchase Inquiries ({listings.filter((l) => l.listing_type === "buyer").length})
              </button>
            </div>

            {/* Search */}
            <div className="flex items-center gap-2 w-full md:w-auto">
              <div className="relative flex-1 md:w-64">
                <Search className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={searchCrop}
                  onChange={(e) => setSearchCrop(e.target.value)}
                  placeholder="Search crop or mandi location..."
                  className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl pl-9 pr-3 py-1.5 text-xs text-slate-900 placeholder-slate-400 outline-none transition-colors"
                />
              </div>
              <button
                onClick={fetchListings}
                className="p-2 border border-slate-200 hover:bg-slate-100 rounded-xl text-slate-600 transition-colors"
                title="Refresh listings"
              >
                <RefreshCw className={`h-4 w-4 ${isLoading ? "animate-spin text-emerald-600" : ""}`} />
              </button>
            </div>
          </div>

          {/* Listings Grid */}
          {isLoading ? (
            <div className="flex justify-center py-24">
              <RefreshCw className="h-8 w-8 animate-spin text-emerald-600" />
            </div>
          ) : filteredListings.length === 0 ? (
            <div className="clean-card p-16 text-center text-slate-400 space-y-3">
              <Store className="h-10 w-10 text-slate-300 mx-auto" />
              <h3 className="font-bold text-slate-700">No active listings matching criteria</h3>
              <p className="text-xs text-slate-400">
                Post a new harvest lot or inquiry to begin trade matching.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
              {filteredListings.map((item) => (
                <div
                  key={item.id}
                  className="clean-card clean-card-hover p-5 space-y-4 flex flex-col justify-between"
                >
                  <div className="space-y-3">
                    <div className="flex items-start justify-between">
                      <div>
                        <span className="text-[11px] font-bold text-slate-400 uppercase tracking-wider block">
                          Crop Lot
                        </span>
                        <div className="flex items-center gap-2 flex-wrap mt-0.5">
                          <h3 className="text-base font-bold text-slate-900">{item.crop}</h3>
                          {item.crop_type_id && (
                            <span className="text-[10px] font-bold text-teal-800 bg-teal-50 border border-teal-200 px-2 py-0.5 rounded-full">
                              {getCropTypeLabel(item.crop, item.crop_type_id)}
                            </span>
                          )}
                        </div>
                      </div>
                      <span className="text-xs font-bold text-emerald-700 bg-emerald-50 px-2.5 py-0.5 rounded-full border border-emerald-200">
                        {item.quantity} {item.unit}
                      </span>
                    </div>

                    <div className="p-3 bg-slate-50 border border-slate-200 rounded-xl flex items-baseline justify-between">
                      <span className="text-xs text-slate-500 font-medium">Offered Rate:</span>
                      <span className="text-base font-bold text-slate-900">
                        ₹{item.price_per_unit.toLocaleString("en-IN")} / {item.unit}
                      </span>
                    </div>

                    <div className="space-y-1 text-xs text-slate-500">
                      <div className="flex items-center gap-1.5">
                        <MapPin className="h-3.5 w-3.5 text-slate-400" />
                        <span>{item.location}</span>
                      </div>
                      {item.description && (
                        <p className="text-[11px] text-slate-600 line-clamp-2 pt-1">{item.description}</p>
                      )}
                    </div>
                  </div>

                  <div className="pt-3 border-t border-slate-100 flex items-center justify-between text-xs">
                    <a
                      href={`tel:${item.contact_number}`}
                      className="w-full py-2 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl flex items-center justify-center gap-1.5 transition-all shadow-sm"
                    >
                      <Phone className="h-3.5 w-3.5" />
                      <span>Call {item.contact_number}</span>
                    </a>
                  </div>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      {/* ─── VIEW 2: MY LISTINGS ──────────────────────────────────────────────── */}
      {viewMode === "my_listings" && (
        <div className="clean-card p-6 bg-white shadow-sm space-y-4">
          <div className="flex items-center justify-between border-b border-slate-100 pb-3">
            <h3 className="text-sm font-bold text-slate-900">My Published Listings</h3>
            <button
              onClick={fetchMyListings}
              className="p-1.5 border border-slate-200 hover:bg-slate-100 rounded-lg text-slate-600 transition-colors"
              title="Refresh my listings"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>

          {myListings.length === 0 ? (
            <div className="py-12 text-center text-slate-400 space-y-2">
              <Store className="h-8 w-8 text-slate-300 mx-auto" />
              <p className="text-xs font-semibold text-slate-600">You have not posted any listings yet.</p>
              <button
                onClick={openCreateModal}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs mt-2"
              >
                <Plus className="h-3.5 w-3.5" />
                Post Your First Lot
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {myListings.map((l) => (
                <div
                  key={l.id}
                  className="p-4 bg-slate-50 border border-slate-200 rounded-2xl flex flex-col justify-between gap-3"
                >
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full border ${
                          l.listing_type === "seller"
                            ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                            : "bg-blue-50 border-blue-200 text-blue-800"
                        }`}
                      >
                        {l.listing_type === "seller" ? "Seller" : "Buyer"}
                      </span>
                      <span
                        className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${
                          l.status === "active"
                            ? "bg-emerald-100 text-emerald-800"
                            : "bg-slate-200 text-slate-600"
                        }`}
                      >
                        {l.status}
                      </span>
                    </div>

                    <div className="flex items-center gap-2 flex-wrap">
                      <h4 className="text-sm font-bold text-slate-900">{l.crop}</h4>
                      {l.crop_type_id && (
                        <span className="text-[10px] font-bold text-teal-800 bg-teal-50 border border-teal-200 px-2 py-0.5 rounded-full">
                          {getCropTypeLabel(l.crop, l.crop_type_id)}
                        </span>
                      )}
                    </div>

                    <div className="text-xs font-semibold text-emerald-700">
                      {l.quantity} {l.unit} @ ₹{l.price_per_unit.toLocaleString("en-IN")}/{l.unit}
                    </div>
                    <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
                      <MapPin className="h-3 w-3 text-slate-400" />
                      <span>{l.location}</span>
                    </div>
                  </div>

                  <div className="flex gap-2 pt-2 border-t border-slate-200">
                    {l.status === "active" && (
                      <button
                        onClick={() => handleCompleteListing(l.id)}
                        className="flex-1 bg-emerald-50 text-emerald-800 border border-emerald-200 text-xs font-bold py-1.5 rounded-xl hover:bg-emerald-100 flex items-center justify-center gap-1 transition-colors"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Complete
                      </button>
                    )}
                    <button
                      onClick={() => handleDeleteListing(l.id)}
                      className="px-3 py-1.5 bg-rose-50 text-rose-600 border border-rose-200 rounded-xl hover:bg-rose-100 flex items-center justify-center gap-1 text-xs font-semibold transition-colors"
                      title="Delete listing"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Delete
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ─── VIEW 3: PRICE ANALYTICS ──────────────────────────────────────────── */}
      {viewMode === "analytics" && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* Selling Recommendations */}
            <div className="clean-card p-6 lg:col-span-2 space-y-4 bg-white shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-emerald-600" />
                  <h3 className="text-sm font-bold text-slate-900">Recommended Selling Windows</h3>
                </div>
                <button
                  onClick={fetchAnalytics}
                  className="p-1.5 border border-slate-200 hover:bg-slate-100 rounded-lg text-slate-600 transition-colors"
                  title="Refresh analytics"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${isLoadingAnalytics ? "animate-spin text-emerald-600" : ""}`} />
                </button>
              </div>

              {isLoadingAnalytics ? (
                <div className="flex justify-center py-10">
                  <RefreshCw className="h-5 w-5 animate-spin text-emerald-600" />
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {analytics?.selling_recommendations.map((rec, i) => (
                    <div
                      key={i}
                      className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl space-y-1.5"
                    >
                      <div className="flex justify-between items-center text-xs font-bold text-slate-900">
                        <span>{rec.crop}</span>
                        <span className="text-emerald-700 font-bold">+{rec.premium_percent}%</span>
                      </div>
                      <div className="text-[11px] text-slate-500">{rec.best_mandi}</div>
                      <p className="text-[11px] text-slate-600 leading-snug pt-1 border-t border-slate-200">
                        {rec.best_time_to_sell}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Demand Ratios */}
            <div className="clean-card p-6 space-y-4 bg-white shadow-sm">
              <h3 className="text-sm font-bold text-slate-900 border-b border-slate-100 pb-3">
                Demand vs Supply Index
              </h3>

              {isLoadingAnalytics ? (
                <div className="flex justify-center py-10">
                  <RefreshCw className="h-5 w-5 animate-spin text-emerald-600" />
                </div>
              ) : (
                <div className="space-y-2.5 max-h-56 overflow-y-auto pr-1">
                  {analytics?.demand_index.map((d, i) => (
                    <div key={i} className="flex justify-between items-center text-xs font-semibold">
                      <span className="text-slate-600">{d.crop}</span>
                      <div className="flex items-center gap-2">
                        <span
                          className={`text-[9px] px-1.5 py-0.5 rounded font-bold ${
                            d.status === "High Demand"
                              ? "bg-emerald-50 text-emerald-800 border border-emerald-200"
                              : d.status.includes("Oversupply")
                              ? "bg-rose-50 text-rose-700 border border-rose-200"
                              : "bg-slate-100 text-slate-600 border border-slate-200"
                          }`}
                        >
                          {d.status}
                        </span>
                        <span className="text-slate-900 font-bold">{d.demand_ratio.toFixed(2)}x</span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Regional Mandi Pricing */}
          <div className="clean-card p-6 bg-white shadow-sm">
            <h3 className="text-sm font-bold text-slate-900 border-b border-slate-100 pb-3 mb-5">
              Regional Mandi Pricing
            </h3>

            {isLoadingAnalytics ? (
              <div className="flex justify-center py-10">
                <RefreshCw className="h-5 w-5 animate-spin text-emerald-600" />
              </div>
            ) : (
              <div className="grid grid-cols-1 lg:grid-cols-4 gap-6">
                <div className="space-y-1.5 lg:border-r lg:border-slate-100 lg:pr-4 max-h-80 overflow-y-auto pr-1">
                  {marketPrices.map((c) => (
                    <button
                      key={c.crop}
                      onClick={() => setActivePriceCrop(c)}
                      className={`w-full text-left p-2.5 rounded-xl border transition-all text-xs font-semibold flex justify-between items-center ${
                        activePriceCrop?.crop === c.crop
                          ? "bg-emerald-50 border-emerald-300 text-emerald-800"
                          : "border-slate-200 text-slate-600 hover:bg-slate-50"
                      }`}
                    >
                      <span>{c.crop}</span>
                      <span className={c.change_percent >= 0 ? "text-emerald-700" : "text-rose-600"}>
                        {c.change_percent >= 0 ? "+" : ""}
                        {c.change_percent}%
                      </span>
                    </button>
                  ))}
                </div>

                <div className="lg:col-span-3 space-y-5">
                  {activePriceCrop && (
                    <>
                      <div className="grid grid-cols-3 gap-3">
                        <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl">
                          <span className="text-[10px] text-slate-400 uppercase tracking-wider font-bold">
                            MSP
                          </span>
                          <div className="text-base font-bold text-slate-900 mt-0.5">
                            {activePriceCrop.msp > 0
                              ? `₹${activePriceCrop.msp.toLocaleString("en-IN")}/qtl`
                              : "No MSP set"}
                          </div>
                        </div>
                        <div className="p-3.5 bg-slate-50 border border-slate-200 rounded-xl">
                          <span className="text-[10px] text-slate-400 uppercase tracking-wider font-bold">
                            Mandi High
                          </span>
                          <div className="text-base font-bold text-slate-900 mt-0.5">
                            ₹{activePriceCrop.high_price.toLocaleString("en-IN")}/qtl
                          </div>
                        </div>
                        <div className="p-3.5 bg-emerald-50/60 border border-emerald-200 rounded-xl">
                          <span className="text-[10px] text-emerald-800 uppercase tracking-wider font-bold">
                            Modal Average
                          </span>
                          <div className="text-base font-bold text-emerald-800 mt-0.5">
                            ₹{activePriceCrop.average_price.toLocaleString("en-IN")}/qtl
                          </div>
                        </div>
                      </div>

                      <div className="space-y-2">
                        <div className="text-xs font-bold text-slate-400 uppercase tracking-wider">
                          Regional Comparisons
                        </div>
                        {activePriceCrop.mandis.map((m, i) => (
                          <div
                            key={i}
                            className="flex justify-between items-center p-3 bg-slate-50 border border-slate-200 rounded-xl text-xs"
                          >
                            <div className="flex items-center gap-2">
                              <MapPin className="h-3.5 w-3.5 text-slate-400" />
                              <span className="font-semibold text-slate-900">{m.name}</span>
                            </div>
                            <div className="flex items-center gap-4">
                              <span className="text-slate-400">Vol: {m.volume_tons} tons</span>
                              <span className="font-bold text-emerald-700">
                                ₹{m.price.toLocaleString("en-IN")}/qtl
                              </span>
                            </div>
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Post Lot Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-sm z-50 flex items-center justify-center p-4 animate-fade-in font-sans">
          <div className="bg-white border border-slate-200 rounded-2xl w-full max-w-lg overflow-hidden shadow-2xl animate-scale-in">
            <div className="border-b border-slate-100 p-6 flex justify-between items-center bg-slate-50/60">
              <div>
                <h3 className="text-base font-bold text-slate-900">Post Lot for Trading</h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  List your harvest or buyer inquiry with expected rate and mandi location.
                </p>
              </div>
              <button
                onClick={() => setShowCreateModal(false)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100 transition-colors"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleCreateListing}>
              <div className="p-6 space-y-4 max-h-[60vh] overflow-y-auto">
                <div>
                  <label className="block text-xs font-bold text-slate-700 mb-1.5">Listing Type</label>
                  <select
                    value={formListingType}
                    onChange={(e) => setFormListingType(e.target.value as "seller" | "buyer")}
                    className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors font-semibold"
                  >
                    <option value="seller">Seller (Farmer listing harvest lot)</option>
                    <option value="buyer">Buyer (Trader purchase inquiry)</option>
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">Crop Name *</label>
                    <input
                      type="text"
                      required
                      value={formCrop}
                      onChange={(e) => {
                        setFormCrop(e.target.value);
                        setFormCropTypeId(null);
                      }}
                      placeholder="e.g. Wheat"
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">Quantity *</label>
                    <input
                      type="number"
                      required
                      min="1"
                      value={formQuantity}
                      onChange={(e) => setFormQuantity(Number(e.target.value))}
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors font-semibold"
                    />
                  </div>
                </div>

                <CropTypeSelector
                  crop={formCrop}
                  value={formCropTypeId}
                  onChange={setFormCropTypeId}
                  id="mandi-module-crop-type"
                />

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">Unit</label>
                    <select
                      value={formUnit}
                      onChange={(e) => setFormUnit(e.target.value)}
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors font-semibold"
                    >
                      <option value="Quintal">Quintal</option>
                      <option value="Ton">Ton</option>
                      <option value="Kg">Kg</option>
                      <option value="Bags">Bags (50kg)</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-bold text-slate-700 mb-1.5">
                      Price Per Unit (₹) *
                    </label>
                    <input
                      type="number"
                      required
                      value={formPrice}
                      onChange={(e) => setFormPrice(Number(e.target.value))}
                      className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors font-semibold"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-bold text-slate-700 mb-1.5">
                    Location / Mandi Bed *
                  </label>
                  <input
                    type="text"
                    required
                    value={formLocation}
                    onChange={(e) => setFormLocation(e.target.value)}
                    placeholder="e.g. Ludhiana Mandi, Punjab"
                    className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors"
                  />
                </div>

                <div>
                  <label className="block text-xs font-bold text-slate-700 mb-1.5">Contact Number *</label>
                  <input
                    type="text"
                    required
                    value={formContact}
                    onChange={(e) => setFormContact(e.target.value)}
                    placeholder="10-digit mobile number"
                    className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2.5 text-xs text-slate-900 outline-none transition-colors"
                  />
                </div>

                <div>
                  <label className="block text-xs font-bold text-slate-700 mb-1.5">
                    Description (Variety, Moisture, Quality)
                  </label>
                  <textarea
                    rows={2}
                    value={formDescription}
                    onChange={(e) => setFormDescription(e.target.value)}
                    placeholder="e.g. Grade A harvested lot with 12% moisture level, ready for immediate dispatch."
                    className="w-full bg-slate-50 border border-slate-200 focus:bg-white focus:border-emerald-600 rounded-xl px-3.5 py-2 text-xs text-slate-900 outline-none transition-colors resize-none"
                  />
                </div>
              </div>

              <div className="border-t border-slate-100 p-5 bg-slate-50/50 flex gap-3">
                <button
                  type="button"
                  onClick={() => setShowCreateModal(false)}
                  className="flex-1 bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 font-semibold py-2.5 rounded-xl text-xs transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="flex-[2] bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white font-bold py-2.5 rounded-xl text-xs transition-all shadow-sm"
                >
                  {isSubmitting ? "Publishing..." : "Confirm & Post"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
