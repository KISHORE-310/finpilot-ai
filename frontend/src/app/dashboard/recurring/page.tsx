"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { formatCurrency, formatDate, getLocalDateString } from "@/lib/utils";
import { Account, Frequency, RecurringTransaction, TransactionType } from "@/types";
import { Badge, EmptyState, Modal, SectionHeader, StatCard, TableSkeleton, useToast } from "@/components/ui";
import { Plus, Repeat, Trash2, CalendarClock } from "lucide-react";

export default function RecurringPage() {
  const { success, error: toastError } = useToast();
  const [items, setItems] = useState<RecurringTransaction[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showModal, setShowModal] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const [name, setName] = useState("");
  const [accountId, setAccountId] = useState("");
  const [amount, setAmount] = useState("");
  const [txType, setTxType] = useState<TransactionType>("expense");
  const [frequency, setFrequency] = useState<Frequency>("MONTHLY");
  const [nextOccurrence, setNextOccurrence] = useState(() => getLocalDateString());

  const loadData = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const [recs, accs] = await Promise.all([
        api.get<RecurringTransaction[]>("/recurring"),
        api.get<Account[]>("/accounts"),
      ]);
      setItems(recs || []);
      setAccounts(accs || []);
      if (accs && accs.length > 0) {
        setAccountId((prev) => (prev && accs.some((a) => a.id === prev) ? prev : accs[0].id));
      }
    } catch (err: any) {
      setError(err?.message || "Failed to load recurring schedules.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!accountId) {
      toastError("Account Required", "Create or select an account first.");
      return;
    }
    try {
      setSubmitting(true);
      await api.post("/recurring", {
        account_id: accountId,
        name,
        amount: parseFloat(amount),
        transaction_type: txType,
        frequency,
        next_occurrence: nextOccurrence,
        is_active: true,
      });
      success("Schedule Added", `"${name}" recurring rule created.`);
      setShowModal(false);
      setName("");
      setAmount("");
      await loadData();
    } catch (err: any) {
      toastError("Creation Failed", err?.message || "Could not create recurring schedule.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (id: string, title: string) => {
    try {
      await api.delete(`/recurring/${id}`);
      success("Schedule Removed", `"${title}" deleted.`);
      await loadData();
    } catch (err: any) {
      toastError("Delete Failed", err?.message || "Could not delete recurring schedule.");
    }
  };

  const activeCount = items.filter((i) => i.is_active).length;

  return (
    <div className="space-y-6">
      <SectionHeader
        title="Recurring Schedules"
        subtitle="Manage predictable monthly subscriptions, EMIs, rent, and recurring income commitments"
      >
        <button
          type="button"
          onClick={() => setShowModal(true)}
          className="px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-xl text-xs font-semibold flex items-center gap-2 transition shadow-md shadow-blue-600/20"
        >
          <Plus className="w-4 h-4" />
          <span>Add Schedule</span>
        </button>
      </SectionHeader>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <StatCard
          label="Active Schedules"
          value={String(activeCount)}
          accentColor="purple"
          icon={<Repeat className="w-4 h-4 text-purple-400" />}
          subtitle={`${items.length} total configured rules`}
        />
        <StatCard
          label="Linked Accounts"
          value={String(accounts.length)}
          accentColor="blue"
          icon={<CalendarClock className="w-4 h-4 text-blue-400" />}
          subtitle="Available depository & card targets"
        />
      </div>

      <div className="bg-[#131622] border border-slate-800/80 rounded-2xl overflow-hidden shadow-sm">
        {loading ? (
          <div className="p-6">
            <TableSkeleton rows={4} cols={5} />
          </div>
        ) : error ? (
          <div className="p-6 text-xs text-rose-400">{error}</div>
        ) : items.length === 0 ? (
          <EmptyState
            title="No Recurring Schedules"
            description="Add subscriptions, rent, SIPs, or salary rules to track upcoming cash commitments."
            actionText="+ Add Schedule"
            onAction={() => setShowModal(true)}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-800/80 text-[11px] font-bold uppercase tracking-wider text-slate-400 bg-[#0a0c14]/50">
                  <th className="px-6 py-3.5">Schedule</th>
                  <th className="px-6 py-3.5">Frequency</th>
                  <th className="px-6 py-3.5">Next Date</th>
                  <th className="px-6 py-3.5 text-right">Amount</th>
                  <th className="px-6 py-3.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-sm">
                {items.map((item) => {
                  const isIncome = item.transaction_type === "income";
                  return (
                    <tr key={item.id} className="hover:bg-slate-800/30 transition">
                      <td className="px-6 py-4 font-semibold text-white">{item.name}</td>
                      <td className="px-6 py-4">
                        <Badge variant="purple" size="sm">{item.frequency}</Badge>
                      </td>
                      <td className="px-6 py-4 font-mono text-xs text-slate-400">
                        {formatDate(item.next_occurrence)}
                      </td>
                      <td className={`px-6 py-4 text-right font-mono font-bold ${isIncome ? "text-emerald-400" : "text-rose-400"}`}>
                        {isIncome ? "+" : "-"}{formatCurrency(item.amount)}
                      </td>
                      <td className="px-6 py-4 text-right">
                        <button
                          type="button"
                          onClick={() => handleDelete(item.id, item.name)}
                          className="p-1.5 text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 rounded-lg transition"
                          title="Delete Schedule"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Modal
        isOpen={showModal}
        onClose={() => setShowModal(false)}
        title="New Recurring Schedule"
        subtitle="Track a repeating income or expense commitment"
      >
        <form onSubmit={handleCreate} className="space-y-4">
          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1.5">Schedule Name</label>
            <input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Home Rent, Netflix, Monthly Salary"
              className="w-full px-3.5 py-2.5 bg-[#0a0c14] border border-slate-800 rounded-xl text-white text-xs sm:text-sm focus:outline-none focus:border-blue-500"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5">Account</label>
              <select
                value={accountId}
                onChange={(e) => setAccountId(e.target.value)}
                required
                className="w-full px-3.5 py-2.5 bg-[#0a0c14] border border-slate-800 rounded-xl text-white text-xs sm:text-sm focus:outline-none focus:border-blue-500"
              >
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>{a.name}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5">Type</label>
              <select
                value={txType}
                onChange={(e) => setTxType(e.target.value as TransactionType)}
                className="w-full px-3.5 py-2.5 bg-[#0a0c14] border border-slate-800 rounded-xl text-white text-xs sm:text-sm focus:outline-none focus:border-blue-500"
              >
                <option value="expense">Expense</option>
                <option value="income">Income</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5">Amount (₹)</label>
              <input
                type="number"
                step="0.01"
                min="0.01"
                required
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                className="w-full px-3.5 py-2.5 bg-[#0a0c14] border border-slate-800 rounded-xl text-white text-xs sm:text-sm focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5">Frequency</label>
              <select
                value={frequency}
                onChange={(e) => setFrequency(e.target.value as Frequency)}
                className="w-full px-3.5 py-2.5 bg-[#0a0c14] border border-slate-800 rounded-xl text-white text-xs sm:text-sm focus:outline-none focus:border-blue-500"
              >
                <option value="DAILY">Daily</option>
                <option value="WEEKLY">Weekly</option>
                <option value="BIWEEKLY">Biweekly</option>
                <option value="MONTHLY">Monthly</option>
                <option value="QUARTERLY">Quarterly</option>
                <option value="YEARLY">Yearly</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-semibold text-slate-300 mb-1.5">Next Date</label>
              <input
                type="date"
                required
                value={nextOccurrence}
                onChange={(e) => setNextOccurrence(e.target.value)}
                className="w-full px-3.5 py-2.5 bg-[#0a0c14] border border-slate-800 rounded-xl text-white text-xs sm:text-sm focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2.5 pt-2">
            <button
              type="button"
              onClick={() => setShowModal(false)}
              className="px-4 py-2 rounded-xl border border-slate-700 text-slate-300 text-xs font-semibold hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-semibold disabled:opacity-50"
            >
              {submitting ? "Saving..." : "Create Schedule"}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
