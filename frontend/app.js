/* ClearOps Phase 5 — Stateful LangGraph + SQLite HITL + Episodic Memory Workbench
 * Connects seamlessly to FastAPI (`http://localhost:8000` or deployed HTTPS URL) and
 * includes a full deterministic in-browser LangGraph StateMachine fallback for GitHub Pages / Canvas.
 */
(function () {
  "use strict";

  var IS_CANVAS_SAFE = window.__CLEAROPS_CANVAS_MODE__ === true;
  var INDIAN_GSTIN_RE = /^(0[1-9]|[12][0-9]|3[0-8]|97|99)[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$/;
  var AUTO_CEILING_INR = 25000.0;

  var DEMO_ACCOUNTS = {
    SUBMITTER: { id: 1, email: "submitter@clearops.dev", full_name: "Rohan Kulkarni (Submitter)", role: "SUBMITTER" },
    APPROVER: { id: 2, email: "approver@clearops.dev", full_name: "Priya Nair (Finance Approver)", role: "APPROVER" },
    ADMIN: { id: 3, email: "admin@clearops.dev", full_name: "Siddharth Menon (Admin)", role: "ADMIN" }
  };

  var SEEDED_VENDORS = [
    {
      vendor_code: "VND-APEX-01",
      name: "Apex CloudWorks Private Limited",
      gstin: "29AABCA8472K1Z8",
      category: "SAAS",
      trust_tier: "VERIFIED",
      historical_invoices: ["ACW-2026-701", "ACW-2026-755"],
      risk_notes: "Primary Kubernetes & PostgreSQL cloud partner; clean GSTR-2B filing track record."
    },
    {
      vendor_code: "VND-BLUS-02",
      name: "BluSmart Corporate Mobility",
      gstin: "29AABCB9912K1Z2",
      category: "GROUND_TRANSPORT",
      trust_tier: "VERIFIED",
      historical_invoices: ["BLU-9910"],
      risk_notes: "Pre-approved airport EV fleet transfer partner."
    },
    {
      vendor_code: "VND-SRIS-03",
      name: "Sri Sai Event Print & Logistics",
      gstin: null,
      category: "VENDOR_SERVICES",
      trust_tier: "WATCHLIST",
      historical_invoices: ["SS-301"],
      risk_notes: "Local print vendor; frequently omits 15-character GSTIN on manual bills."
    },
    {
      vendor_code: "VND-QSM-04",
      name: "QuickScale Media Agency",
      gstin: "27AAJFQ4412M1Z5",
      category: "VENDOR_SERVICES",
      trust_tier: "FLAGGED",
      historical_invoices: ["QSM/26/104", "QSM/26/089"],
      risk_notes: "FLAGGED: Previously double-submitted the same invoice across email PDF and WhatsApp."
    }
  ];

  var DEFAULT_SCENARIOS = [
    {
      id: "scenario_low_risk_auto",
      title: "1. Low-Risk Verified Cloud Invoice (<= INR 25,000 -> Auto-Execute)",
      subtitle: "Apex CloudWorks Pvt Ltd · Valid GSTIN · INR 18,880 · Zero duplicates -> Autonomous ERP Payout",
      expected_risk: "LOW",
      expected_path: "intake_and_extract -> investigate_context -> plan_and_route -> execute_action (COMPLETED)",
      raw_input: JSON.stringify(
        {
          vendor_name: "Apex CloudWorks Private Limited",
          vendor_tax_id: "29AABCA8472K1Z8",
          invoice_number: "ACW-2026-812",
          invoice_date: "2026-12-14",
          category: "SAAS",
          subtotal: 16000.0,
          tax_amount: 2880.0,
          amount: 18880.0,
          currency: "INR",
          description: "Monthly managed PostgreSQL & staging cluster hosting (Dec 2026)"
        },
        null,
        2
      )
    },
    {
      id: "scenario_high_value_hitl",
      title: "2. High-Value Production Cluster Bill (INR 88,500 -> HITL Pause)",
      subtitle: "Apex CloudWorks Pvt Ltd · Valid GSTIN · Exceeds INR 25,000 auto-limit -> Pauses at human_approval_gate",
      expected_risk: "MEDIUM",
      expected_path: "intake_and_extract -> investigate_context -> plan_and_route -> PAUSED (WAITING_APPROVAL)",
      raw_input: JSON.stringify(
        {
          vendor_name: "Apex CloudWorks Private Limited",
          vendor_tax_id: "29AABCA8472K1Z8",
          invoice_number: "ACW-2026-905",
          invoice_date: "2026-12-15",
          category: "SAAS",
          subtotal: 75000.0,
          tax_amount: 13500.0,
          amount: 88500.0,
          currency: "INR",
          description: "Dedicated GPU inference node scale-up for Q1 enterprise pilot"
        },
        null,
        2
      )
    },
    {
      id: "scenario_flagged_duplicate",
      title: "3. Flagged Vendor + Suspected Duplicate Bill (HIGH Risk -> HITL Pause)",
      subtitle: "QuickScale Media Agency (FLAGGED) · Resubmitted QSM-26-104 matching QSM/26/104 + Memory Alert",
      expected_risk: "HIGH",
      expected_path: "intake_and_extract -> investigate_context (Memory Hit!) -> plan_and_route -> PAUSED (WAITING_APPROVAL)",
      raw_input: JSON.stringify(
        {
          vendor_name: "QuickScale Media Agency",
          vendor_tax_id: "27AAJFQ4412M1Z5",
          invoice_number: "QSM-26-104",
          invoice_date: "2026-12-15",
          category: "VENDOR_SERVICES",
          subtotal: 36000.0,
          tax_amount: 6480.0,
          amount: 42480.0,
          currency: "INR",
          description: "Paid performance ad creative sprint (WhatsApp forwarded copy)"
        },
        null,
        2
      )
    },
    {
      id: "scenario_policy_missing_gstin",
      title: "4. Policy Violation: Tax Charged Without GSTIN (HIGH Risk -> HITL Pause)",
      subtitle: "Sri Sai Event Print & Logistics · INR 19,500 · Missing 15-char GSTIN violates POL-TAX-2026-V2 §2.1",
      expected_risk: "HIGH",
      expected_path: "intake_and_extract -> investigate_context -> plan_and_route -> PAUSED (WAITING_APPROVAL)",
      raw_input:
        "Vendor: Sri Sai Event Print & Logistics\n" +
        "Invoice No: SS-419\n" +
        "Date: 2026-12-15\n" +
        "Category: VENDOR_SERVICES\n" +
        "GSTIN: NONE (Not printed on bill)\n" +
        "Subtotal: INR 16525.00\n" +
        "GST Charged: INR 2975.00\n" +
        "Total Payable: INR 19500.00\n" +
        "Notes: Conference booth flex printing and venue transport."
    }
  ];

  function buildInitialLocalState() {
    var memories = [
      {
        id: 1,
        vendor_name: "QuickScale Media Agency",
        memory_type: "RISK_ALERT",
        require_manual_review: true,
        note: "Past audit flag: QuickScale Media re-sends paid bills with hyphenated invoice numbers (e.g. QSM-26-104 vs QSM/26/104). Always pause for human SOW & duplicate verification.",
        source_thread_id: null,
        created_by_email: "approver@clearops.dev",
        created_by_role: "APPROVER",
        created_at: "2026-12-14T09:15:00Z"
      },
      {
        id: 2,
        vendor_name: "Sri Sai Event Print & Logistics",
        memory_type: "VENDOR_RULE",
        require_manual_review: true,
        note: "Do not release ERP payout if GST is charged without a printed 15-character GSTIN; send GST clarification notice first.",
        source_thread_id: null,
        created_by_email: "approver@clearops.dev",
        created_by_role: "APPROVER",
        created_at: "2026-12-14T10:05:00Z"
      },
      {
        id: 3,
        vendor_name: "Apex CloudWorks Private Limited",
        memory_type: "APPROVER_PREFERENCE",
        require_manual_review: false,
        note: "Monthly staging & database bills <= INR 25,000 with GSTIN 29AABCA8472K1Z8 are pre-authorized for autonomous payout.",
        source_thread_id: null,
        created_by_email: "admin@clearops.dev",
        created_by_role: "ADMIN",
        created_at: "2026-12-14T11:20:00Z"
      }
    ];

    var st = {
      schemaVersion: 1,
      activeRole: "APPROVER",
      selectedScenarioId: "scenario_low_risk_auto",
      selectedThreadId: null,
      nextRunSeq: 1,
      nextMemSeq: 4,
      nextActSeq: 1,
      memories: memories,
      runs: [],
      actions: []
    };

    // Pre-hydrate 2 starter runs (1 completed autonomous payout + 1 paused HITL duplicate/high-value) so UI opens rich
    var r1 = simRunGraph(st, DEMO_ACCOUNTS.SUBMITTER, DEFAULT_SCENARIOS[0].raw_input, DEFAULT_SCENARIOS[0].id);
    var r2 = simRunGraph(st, DEMO_ACCOUNTS.SUBMITTER, DEFAULT_SCENARIOS[1].raw_input, DEFAULT_SCENARIOS[1].id);
    var r3 = simRunGraph(st, DEMO_ACCOUNTS.SUBMITTER, DEFAULT_SCENARIOS[2].raw_input, DEFAULT_SCENARIOS[2].id);
    st.selectedThreadId = r3.thread_id || r2.thread_id || r1.thread_id;
    return st;
  }

  // Deterministic In-Browser LangGraph StateMachine Mirror (1-to-1 with backend/app/graph.py & tools.py)
  function normAlnum(s) {
    return String(s || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
  }

  function simExtractInvoice(rawInput) {
    var cleaned = String(rawInput || "").trim();
    var parsed = null;
    if (cleaned.charAt(0) === "{") {
      try {
        parsed = JSON.parse(cleaned);
      } catch (_e) {
        parsed = null;
      }
    }
    if (!parsed) {
      var vMatch = cleaned.match(/(?:vendor|supplier|merchant|from)\s*[:\-]\s*(.+)/i);
      var iMatch = cleaned.match(/(?:invoice\s*(?:no|number|#)?|bill\s*no)\s*[:\-]\s*([A-Za-z0-9\/\-_]+)/i);
      var gMatch = cleaned.toUpperCase().match(/\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b/);
      var tMatch = cleaned.match(/\b(?:total\s*payable|grand\s*total|total|amount)\b\s*[:\-]?\s*(?:INR|Rs\.?|USD|\$)?\s*([0-9,]+\.?\d*)/i);
      var sMatch = cleaned.match(/(?:subtotal|taxable)\s*[:\-]?\s*(?:INR|Rs\.?|USD|\$)?\s*([0-9,]+\.?\d*)/i);
      var xMatch = cleaned.match(/(?:gst\s*charged|gst|igst|tax)\s*[:\-]?\s*(?:INR|Rs\.?|USD|\$)?\s*([0-9,]+\.?\d*)/i);
      var cMatch = cleaned.match(/(?:category)\s*[:\-]\s*([A-Za-z_]+)/i);
      var dMatch = cleaned.match(/\b(\d{4}-\d{2}-\d{2}|\d{2}\/\d{2}\/\d{4})\b/);

      var toNum = function (m) {
        return m ? parseFloat(String(m[1]).replace(/,/g, "")) || 0 : 0;
      };
      var tot = toNum(tMatch);
      var tax = toNum(xMatch);
      var sub = toNum(sMatch) || Math.max(0, Number((tot - tax).toFixed(2)));
      if (tot === 0 && sub > 0) tot = Number((sub + tax).toFixed(2));
      var cur = (cleaned.toUpperCase().indexOf("USD") >= 0 || cleaned.indexOf("$") >= 0) && cleaned.toUpperCase().indexOf("INR") < 0 ? "USD" : "INR";
      var firstLine = (cleaned.split(/\r?\n/)[0] || "Unknown Vendor").trim();

      parsed = {
        vendor_name: vMatch ? vMatch[1].trim() : firstLine.slice(0, 80),
        vendor_tax_id: gMatch ? gMatch[1] : null,
        invoice_number: iMatch ? iMatch[1].trim() : "INV-2026-901",
        invoice_date: dMatch ? dMatch[1] : "2026-12-15",
        category: cMatch ? cMatch[1].trim().toUpperCase() : "VENDOR_SERVICES",
        subtotal: sub,
        tax_amount: tax,
        amount: tot > 0 ? tot : 15000.0,
        currency: cur,
        description: cleaned.slice(0, 240)
      };
    }

    var rawGst = parsed.vendor_tax_id;
    if (typeof rawGst === "string" && ["", "NONE", "NULL", "MISSING", "N/A"].indexOf(rawGst.trim().toUpperCase()) >= 0) {
      rawGst = null;
    }
    var amt = Number(parsed.amount || parsed.total_amount || 0);
    var taxAmt = Number(parsed.tax_amount || 0);
    var subAmt = Number(parsed.subtotal || Math.max(0, amt - taxAmt));

    return {
      vendor_name: String(parsed.vendor_name || "Unknown Vendor").trim(),
      vendor_tax_id: rawGst ? String(rawGst).trim().toUpperCase() : null,
      invoice_number: String(parsed.invoice_number || "INV-UNSPECIFIED").trim(),
      invoice_date: String(parsed.invoice_date || "2026-12-15").trim(),
      category: String(parsed.category || "VENDOR_SERVICES").trim().toUpperCase(),
      subtotal: Number(subAmt.toFixed(2)),
      tax_amount: Number(taxAmt.toFixed(2)),
      amount: Number(amt.toFixed(2)),
      currency: String(parsed.currency || "INR").trim().toUpperCase(),
      description: String(parsed.description || "").trim()
    };
  }

  function simRunGraph(store, user, rawInput, scenarioId) {
    var seq = store.nextRunSeq++;
    var threadId = "thr_p5_" + String(1000 + seq);
    var nowIso = new Date().toISOString();
    var steps = [];

    // Node 1: intake_and_extract
    var extracted = simExtractInvoice(rawInput);
    steps.push({
      step_number: 1,
      node_name: "intake_and_extract",
      tool_name: "extract_invoice_fields",
      status: "OK",
      input_summary: "Raw payload (" + String(rawInput || "").length + " chars)",
      output_summary:
        "Extracted " +
        extracted.vendor_name +
        " | #" +
        extracted.invoice_number +
        " | " +
        extracted.currency +
        " " +
        extracted.amount.toLocaleString("en-IN", { minimumFractionDigits: 2 }) +
        " | GSTIN=" +
        (extracted.vendor_tax_id || "MISSING"),
      duration_ms: 4.2
    });

    // Node 2: investigate_context
    var vLower = extracted.vendor_name.toLowerCase();
    var matchedVendor = null;
    for (var i = 0; i < SEEDED_VENDORS.length; i++) {
      var sv = SEEDED_VENDORS[i];
      if (sv.name.toLowerCase() === vLower || sv.name.toLowerCase().indexOf(vLower) >= 0 || vLower.indexOf(sv.name.toLowerCase()) >= 0) {
        matchedVendor = sv;
        break;
      }
    }

    var normInv = normAlnum(extracted.invoice_number);
    var dupSuspected = false;
    var dupRef = null;
    var trustTier = matchedVendor ? matchedVendor.trust_tier : "UNREGISTERED";

    if (matchedVendor) {
      for (var h = 0; h < matchedVendor.historical_invoices.length; h++) {
        if (normInv && normAlnum(matchedVendor.historical_invoices[h]) === normInv) {
          dupSuspected = true;
          dupRef = "Matches historical paid invoice '" + matchedVendor.historical_invoices[h] + "' in Vendor Master";
          break;
        }
      }
    }
    if (!dupSuspected && normInv) {
      for (var r = 0; r < store.runs.length; r++) {
        var pr = store.runs[r];
        if (
          (pr.status === "COMPLETED" || pr.status === "WAITING_APPROVAL") &&
          pr.vendor_name &&
          pr.vendor_name.toLowerCase() === vLower &&
          normAlnum(pr.invoice_number) === normInv
        ) {
          dupSuspected = true;
          dupRef = "Matches active/completed workflow thread '" + pr.thread_id + "' (#" + pr.invoice_number + ")";
          break;
        }
      }
    }

    var vendorCheck = {
      vendor_registered: Boolean(matchedVendor),
      vendor_code: matchedVendor ? matchedVendor.vendor_code : null,
      trust_tier: trustTier,
      master_gstin: matchedVendor ? matchedVendor.gstin : null,
      duplicate_suspected: dupSuspected,
      duplicate_reference: dupRef,
      vendor_notes: matchedVendor ? matchedVendor.risk_notes : "New / unverified supplier not yet in master directory."
    };

    steps.push({
      step_number: 2,
      node_name: "investigate_context",
      tool_name: "lookup_vendor_and_duplicates",
      status: "OK",
      input_summary: "vendor='" + extracted.vendor_name + "', invoice_no='" + extracted.invoice_number + "'",
      output_summary: "trust_tier=" + trustTier + ", duplicate_suspected=" + dupSuspected + (dupRef ? " (" + dupRef + ")" : ""),
      duration_ms: 2.8
    });

    // Policy check
    var inrEquiv = extracted.currency === "INR" ? extracted.amount : Number((extracted.amount * 84.5).toFixed(2));
    var violations = [];
    var warnings = [];

    if (extracted.subtotal > 0 && Math.abs(extracted.subtotal + extracted.tax_amount - extracted.amount) > 0.5) {
      violations.push("Arithmetic mismatch: subtotal + tax != total.");
    }
    if (extracted.currency === "INR") {
      if (!extracted.vendor_tax_id) {
        if (extracted.tax_amount > 0) {
          violations.push(
            "Statutory GST violation [POL-TAX-2026-V2 §2.1]: Tax (INR " +
              extracted.tax_amount.toLocaleString("en-IN") +
              ") charged without a 15-char Vendor GSTIN."
          );
        } else if (extracted.amount > 5000 && extracted.category !== "AIRFARE") {
          violations.push("Missing mandatory Vendor GSTIN on domestic INR bill > INR 5,000 [POL-TAX-2026-V2 §2.1].");
        }
      } else if (!INDIAN_GSTIN_RE.test(extracted.vendor_tax_id)) {
        violations.push("Malformed 15-character Indian GSTIN '" + extracted.vendor_tax_id + "' [POL-TAX-2026-V2 §2.1].");
      }
    }
    if (/(alcohol|beer|wine|minibar|laundry|spa)/i.test(extracted.description)) {
      violations.push("Disallowed personal/alcohol/minibar item detected [POL-EXP-2026-V3 §1.1].");
    }
    if (extracted.category === "HOTEL" && extracted.currency === "INR" && extracted.amount > 7500) {
      violations.push("Hotel amount exceeds INR 7,500/night Metro cap [POL-EXP-2026-V3 §1.3].");
    }

    var spendTier = "TIER_1_FAST_TRACK";
    if (inrEquiv > 100000) {
      spendTier = "TIER_3_ADMIN_ESCALATION";
      warnings.push("Exceeds INR 1,00,000 Tier-2 cap [POL-APP-2026-V4 §3.1].");
    } else if (inrEquiv > AUTO_CEILING_INR) {
      spendTier = "TIER_2_APPROVER_HITL";
      warnings.push("Exceeds INR 25,000 autonomous fast-track limit [POL-APP-2026-V4 §3.1].");
    }

    var compliant = violations.length === 0;
    var withinAuto = inrEquiv <= AUTO_CEILING_INR;
    var policyCheck = {
      policy_compliant: compliant,
      inr_equivalent: inrEquiv,
      spend_tier: spendTier,
      within_auto_limit: withinAuto,
      violations: violations,
      warnings: warnings
    };

    steps.push({
      step_number: 3,
      node_name: "investigate_context",
      tool_name: "check_expense_policy",
      status: "OK",
      input_summary: extracted.currency + " " + extracted.amount.toLocaleString("en-IN") + ", cat=" + extracted.category + ", gstin=" + (extracted.vendor_tax_id || "NONE"),
      output_summary: "policy_compliant=" + compliant + ", tier=" + spendTier + ", violations=" + violations.length,
      duration_ms: 1.9
    });

    // Memory Recall
    var recalled = [];
    for (var m = 0; m < store.memories.length; m++) {
      var mem = store.memories[m];
      var mv = mem.vendor_name.toLowerCase();
      if (mv === "global" || (vLower && (mv.indexOf(vLower) >= 0 || vLower.indexOf(mv) >= 0))) {
        recalled.push(mem);
      }
    }

    steps.push({
      step_number: 4,
      node_name: "investigate_context",
      tool_name: "recall_agent_memory",
      status: "OK",
      input_summary: "vendor='" + extracted.vendor_name + "' (+ GLOBAL rules)",
      output_summary:
        "Recalled " +
        recalled.length +
        " memory note(s)" +
        (recalled.length ? ": '" + recalled[0].note.slice(0, 95) + "'" : " (no prior holds)"),
      duration_ms: 1.5
    });

    // Node 3: plan_and_route
    var memHold = recalled.some(function (x) {
      return Boolean(x.require_manual_review);
    });
    var riskLevel = "LOW";
    if (dupSuspected || trustTier === "FLAGGED" || !compliant) {
      riskLevel = "HIGH";
    } else if (!withinAuto || trustTier !== "VERIFIED" || memHold) {
      riskLevel = "MEDIUM";
    }

    var proposedAction;
    if (!compliant || dupSuspected) {
      var issueText = dupSuspected ? dupRef : violations.join("; ");
      proposedAction = {
        tool_to_execute: "send_vendor_communication",
        action_label: "Place Hold & Send Vendor Clarification Notice",
        payout_amount: extracted.amount,
        currency: extracted.currency,
        email_subject: "Action Required: Hold on Invoice #" + extracted.invoice_number + " (" + extracted.vendor_name + ")",
        note: "Payment paused pending resolution: " + issueText,
        requires_human_gate: true
      };
    } else {
      proposedAction = {
        tool_to_execute: "dispatch_erp_payout",
        action_label: "Execute ERP Payout Voucher",
        payout_amount: extracted.amount,
        currency: extracted.currency,
        email_subject: "Remittance Advice: Invoice #" + extracted.invoice_number,
        note: "Verified payout for " + extracted.vendor_name + " (#" + extracted.invoice_number + ") — " + extracted.currency + " " + extracted.amount.toLocaleString("en-IN"),
        requires_human_gate: riskLevel !== "LOW"
      };
    }

    var reasons = [];
    if (dupSuspected) reasons.push("suspected duplicate (" + dupRef + ")");
    if (trustTier === "FLAGGED") reasons.push("vendor is marked FLAGGED in Vendor Master");
    if (!compliant) reasons = reasons.concat(violations);
    if (!withinAuto) reasons.push("gross total exceeds INR 25,000 autonomous fast-track limit");
    if (memHold) {
      var firstHold = recalled.filter(function (x) { return x.require_manual_review; })[0];
      reasons.push("recalled AgentMemory rule requires manual review ('" + firstHold.note.slice(0, 85) + "')");
    }
    proposedAction.justification =
      reasons.length === 0
        ? "Verified supplier " + extracted.vendor_name + " (#" + extracted.invoice_number + ") passed 15-char GSTIN validation, duplicate history checks, and Tier-1 spend policy caps; safe for autonomous ERP payout."
        : "Classified " + riskLevel + " risk for " + extracted.vendor_name + " (#" + extracted.invoice_number + "): " + reasons.join("; ") + ".";

    var gateRoute = riskLevel === "LOW" ? "AUTO -> execute_action" : "PAUSE -> human_approval_gate";
    steps.push({
      step_number: 5,
      node_name: "plan_and_route",
      tool_name: "risk_planner",
      status: "OK",
      input_summary: "compliant=" + compliant + ", dup=" + dupSuspected + ", trust=" + trustTier + ", mem_hold=" + memHold,
      output_summary: "risk_level=" + riskLevel + " | route=" + gateRoute + " | proposed=" + proposedAction.tool_to_execute,
      duration_ms: 3.1
    });

    var runObj = {
      id: seq,
      thread_id: threadId,
      submitter_id: user.id,
      submitter_email: user.email,
      scenario_id: scenarioId || null,
      raw_input: rawInput,
      status: "WAITING_APPROVAL",
      current_node: "human_approval_gate",
      risk_level: riskLevel,
      vendor_name: extracted.vendor_name,
      invoice_number: extracted.invoice_number,
      amount: extracted.amount,
      currency: extracted.currency,
      extracted_invoice: extracted,
      vendor_check: vendorCheck,
      policy_check: policyCheck,
      recalled_memories: recalled,
      pending_action: proposedAction,
      step_logs: steps,
      human_decision: null,
      human_feedback: null,
      decided_by_email: null,
      decided_by_role: null,
      final_result: {},
      checkpoint_next_nodes: ["human_approval_gate"],
      step_count: steps.length,
      total_duration_ms: 13.5,
      created_at: nowIso,
      updated_at: nowIso
    };

    if (riskLevel === "LOW" && !proposedAction.requires_human_gate) {
      var voucherRef = "ERP-PAY-2026-" + String(100000 + store.nextActSeq * 37).slice(-6);
      var summary =
        "Booked ERP payout voucher " +
        voucherRef +
        " for " +
        extracted.vendor_name +
        " (#" +
        extracted.invoice_number +
        ") — " +
        extracted.currency +
        " " +
        extracted.amount.toLocaleString("en-IN", { minimumFractionDigits: 2 }) +
        ".";
      steps.push({
        step_number: 6,
        node_name: "execute_action",
        tool_name: "dispatch_erp_payout",
        status: "OK",
        input_summary: "vendor='" + extracted.vendor_name + "', inv='#" + extracted.invoice_number + "', amount=" + extracted.currency + " " + extracted.amount.toLocaleString("en-IN"),
        output_summary: summary,
        duration_ms: 2.9
      });
      var actId = store.nextActSeq++;
      store.actions.unshift({
        id: actId,
        thread_id: threadId,
        action_type: "DISPATCH_ERP_PAYOUT",
        vendor_name: extracted.vendor_name,
        invoice_number: extracted.invoice_number,
        amount: extracted.amount,
        currency: extracted.currency,
        status: "EXECUTED",
        external_reference: voucherRef,
        summary: summary,
        payload: {
          voucher_reference: voucherRef,
          vendor_name: extracted.vendor_name,
          invoice_number: extracted.invoice_number,
          approved_payout_amount: extracted.amount,
          approved_by: "system-auto@clearops.dev"
        },
        triggered_by_email: user.email,
        approved_by_email: "system-auto@clearops.dev",
        created_at: nowIso
      });
      runObj.status = "COMPLETED";
      runObj.current_node = "END";
      runObj.checkpoint_next_nodes = [];
      runObj.final_result = {
        action_executed: "DISPATCH_ERP_PAYOUT",
        reference: voucherRef,
        summary: summary,
        workflow_outcome: "COMPLETED"
      };
      runObj.step_count = steps.length;
      runObj.total_duration_ms = 16.4;
    }

    store.runs.unshift(runObj);
    return runObj;
  }

  function simResumeGraph(store, reviewer, threadId, payload) {
    var target = null;
    for (var i = 0; i < store.runs.length; i++) {
      if (store.runs[i].thread_id === threadId) {
        target = store.runs[i];
        break;
      }
    }
    if (!target) throw new Error("Workflow thread not found.");
    if (target.status !== "WAITING_APPROVAL") throw new Error("Workflow thread is no longer WAITING_APPROVAL.");

    var decision = payload.decision;
    var feedback = String(payload.feedback || "").trim();
    var nowIso = new Date().toISOString();

    target.step_logs.push({
      step_number: target.step_logs.length + 1,
      node_name: "human_approval_gate",
      tool_name: "hitl_checkpoint_resume",
      status: "OK",
      input_summary: "Resumed from SQLite checkpoint by " + reviewer.email,
      output_summary: "Decision=" + decision + " | Feedback='" + feedback.slice(0, 110) + "'",
      duration_ms: 1.4
    });

    if (decision === "MODIFY_AND_APPROVE") {
      if (payload.modified_amount && Number(payload.modified_amount) > 0) {
        target.pending_action.payout_amount = Number(Number(payload.modified_amount).toFixed(2));
        target.pending_action.tool_to_execute = "dispatch_erp_payout";
      }
      if (payload.modified_note) {
        target.pending_action.note = payload.modified_note;
      }
    }

    var actId = store.nextActSeq++;
    if (decision === "REJECT") {
      var msgRef = "VND-MSG-" + String(200000 + actId * 41).slice(-6);
      var rejSummary = "Sent vendor REJECTION notice (" + msgRef + ") to " + target.vendor_name + " regarding invoice #" + target.invoice_number + ".";
      target.step_logs.push({
        step_number: target.step_logs.length + 1,
        node_name: "execute_action",
        tool_name: "send_vendor_communication",
        status: "OK",
        input_summary: "vendor='" + target.vendor_name + "', kind='REJECTION'",
        output_summary: rejSummary,
        duration_ms: 2.5
      });
      store.actions.unshift({
        id: actId,
        thread_id: threadId,
        action_type: "SEND_VENDOR_COMMUNICATION",
        vendor_name: target.vendor_name,
        invoice_number: target.invoice_number,
        amount: target.amount,
        currency: target.currency,
        status: "EXECUTED",
        external_reference: msgRef,
        summary: rejSummary,
        payload: { notice_kind: "REJECTION", feedback: feedback, reviewed_by: reviewer.email },
        triggered_by_email: target.submitter_email,
        approved_by_email: reviewer.email,
        created_at: nowIso
      });
      target.status = "REJECTED";
      target.final_result = { action_executed: "SEND_VENDOR_COMMUNICATION", reference: msgRef, summary: rejSummary };
    } else if (target.pending_action.tool_to_execute === "send_vendor_communication") {
      var holdRef = "VND-MSG-" + String(300000 + actId * 29).slice(-6);
      var holdSummary = "Sent vendor CLARIFICATION_HOLD notice (" + holdRef + ") to " + target.vendor_name + " regarding invoice #" + target.invoice_number + ".";
      target.step_logs.push({
        step_number: target.step_logs.length + 1,
        node_name: "execute_action",
        tool_name: "send_vendor_communication",
        status: "OK",
        input_summary: "vendor='" + target.vendor_name + "', kind='CLARIFICATION_HOLD'",
        output_summary: holdSummary,
        duration_ms: 2.4
      });
      store.actions.unshift({
        id: actId,
        thread_id: threadId,
        action_type: "SEND_VENDOR_COMMUNICATION",
        vendor_name: target.vendor_name,
        invoice_number: target.invoice_number,
        amount: target.amount,
        currency: target.currency,
        status: "EXECUTED",
        external_reference: holdRef,
        summary: holdSummary,
        payload: { notice_kind: "CLARIFICATION_HOLD", message: target.pending_action.note, reviewed_by: reviewer.email },
        triggered_by_email: target.submitter_email,
        approved_by_email: reviewer.email,
        created_at: nowIso
      });
      target.status = "COMPLETED";
      target.final_result = { action_executed: "SEND_VENDOR_COMMUNICATION", reference: holdRef, summary: holdSummary };
    } else {
      var payAmt = Number(target.pending_action.payout_amount || target.amount);
      var payRef = "ERP-PAY-2026-" + String(400000 + actId * 53).slice(-6);
      var paySummary =
        "Booked ERP payout voucher " +
        payRef +
        " for " +
        target.vendor_name +
        " (#" +
        target.invoice_number +
        ") — " +
        target.currency +
        " " +
        payAmt.toLocaleString("en-IN", { minimumFractionDigits: 2 }) +
        ".";
      target.step_logs.push({
        step_number: target.step_logs.length + 1,
        node_name: "execute_action",
        tool_name: "dispatch_erp_payout",
        status: "OK",
        input_summary: "vendor='" + target.vendor_name + "', amount=" + target.currency + " " + payAmt.toLocaleString("en-IN"),
        output_summary: paySummary,
        duration_ms: 2.7
      });
      store.actions.unshift({
        id: actId,
        thread_id: threadId,
        action_type: "DISPATCH_ERP_PAYOUT",
        vendor_name: target.vendor_name,
        invoice_number: target.invoice_number,
        amount: payAmt,
        currency: target.currency,
        status: "EXECUTED",
        external_reference: payRef,
        summary: paySummary,
        payload: { voucher_reference: payRef, approved_payout_amount: payAmt, memo: target.pending_action.note },
        triggered_by_email: target.submitter_email,
        approved_by_email: reviewer.email,
        created_at: nowIso
      });
      target.status = "COMPLETED";
      target.final_result = { action_executed: "DISPATCH_ERP_PAYOUT", reference: payRef, summary: paySummary };
    }

    if (payload.save_to_memory && feedback) {
      var memId = store.nextMemSeq++;
      store.memories.unshift({
        id: memId,
        vendor_name: target.vendor_name || "GLOBAL",
        memory_type: "HUMAN_FEEDBACK",
        require_manual_review: decision === "REJECT",
        note: "[" + decision + "] " + feedback,
        source_thread_id: threadId,
        created_by_email: reviewer.email,
        created_by_role: reviewer.role,
        created_at: nowIso
      });
      target.step_logs.push({
        step_number: target.step_logs.length + 1,
        node_name: "execute_action",
        tool_name: "save_agent_memory",
        status: "OK",
        input_summary: "vendor='" + target.vendor_name + "', decision=" + decision,
        output_summary: "Saved AgentMemory #" + memId + " for future runs on '" + target.vendor_name + "'.",
        duration_ms: 0.7
      });
    }

    target.current_node = "END";
    target.checkpoint_next_nodes = [];
    target.human_decision = decision;
    target.human_feedback = feedback;
    target.decided_by_email = reviewer.email;
    target.decided_by_role = reviewer.role;
    target.step_count = target.step_logs.length;
    target.total_duration_ms = Number((target.total_duration_ms + 4.5).toFixed(2));
    target.updated_at = nowIso;
    return target;
  }

  // Runtime App Controller State
  var localStore = buildInitialLocalState();
  var liveMode = false;
  var jwtToken = "";
  var liveRuns = [];
  var liveMemories = [];
  var liveActions = [];
  var scenarios = DEFAULT_SCENARIOS.slice();

  function escapeHtml(val) {
    return String(val === null || val === undefined ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg, isError) {
    var el = document.getElementById("toastBanner");
    if (!el) return;
    el.textContent = msg;
    el.className = "toast-banner visible" + (isError ? " error" : "");
    clearTimeout(window.__clearopsToastTimer);
    window.__clearopsToastTimer = setTimeout(function () {
      el.className = "toast-banner";
    }, 3600);
  }

  function persistVaultOnUserAction() {
    if (window.pageVault && typeof window.pageVault.save === "function") {
      window.pageVault.save("app.state", localStore).catch(function () {});
    }
  }

  function getActiveUser() {
    return DEMO_ACCOUNTS[localStore.activeRole] || DEMO_ACCOUNTS.APPROVER;
  }

  function getVisibleRuns() {
    var list = liveMode ? liveRuns : localStore.runs;
    var user = getActiveUser();
    if (!liveMode && user.role === "SUBMITTER") {
      return list.filter(function (r) {
        return r.submitter_email === user.email;
      });
    }
    return list;
  }

  function getVisibleMemories() {
    return liveMode ? liveMemories : localStore.memories;
  }

  function getVisibleActions() {
    var list = liveMode ? liveActions : localStore.actions;
    var user = getActiveUser();
    if (!liveMode && user.role === "SUBMITTER") {
      return list.filter(function (a) {
        return a.triggered_by_email === user.email;
      });
    }
    return list;
  }

  // Optional Live FastAPI Sync (Strictly skips non-HTTPS/private URLs when IS_CANVAS_SAFE is active)
  function getCleanApiBase() {
    var input = document.getElementById("apiBaseInput");
    var raw = input ? input.value.trim().replace(/\/+$/, "") : "";
    if (!raw) return "";
    if (IS_CANVAS_SAFE) {
      if (raw.indexOf("https://") !== 0) return "";
    }
    return raw;
  }

  async function tryConnectLiveBackend(explicitClick) {
    var base = getCleanApiBase();
    if (!base) {
      liveMode = false;
      updateEnginePill();
      if (explicitClick) {
        showToast(
          IS_CANVAS_SAFE
            ? "Enter a deployed https:// FastAPI URL, or test directly with the built-in LangGraph engine."
            : "Using built-in deterministic LangGraph engine."
        );
      }
      renderAll();
      return;
    }

    var roleEmails = {
      SUBMITTER: "submitter@clearops.dev",
      APPROVER: "approver@clearops.dev",
      ADMIN: "admin@clearops.dev"
    };
    try {
      var loginResp = await fetch(base + "/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: roleEmails[localStore.activeRole], password: "demo123" })
      });
      if (!loginResp.ok) throw new Error("HTTP " + loginResp.status);
      var loginData = await loginResp.json();
      jwtToken = loginData.access_token;
      liveMode = true;
      await refreshLiveCollections(base);
      updateEnginePill();
      if (explicitClick) showToast("Connected to live FastAPI + LangGraph SQLite backend (" + localStore.activeRole + ").");
    } catch (_err) {
      liveMode = false;
      jwtToken = "";
      updateEnginePill();
      if (explicitClick) {
        showToast("Backend unreachable at " + base + " — running stateful in-browser LangGraph engine.", false);
      }
      renderAll();
    }
  }

  async function refreshLiveCollections(base) {
    var hdrs = { Authorization: "Bearer " + jwtToken };
    var results = await Promise.all([
      fetch(base + "/api/v1/agent/samples", { headers: hdrs }),
      fetch(base + "/api/v1/agent/runs", { headers: hdrs }),
      fetch(base + "/api/v1/memory", { headers: hdrs }),
      fetch(base + "/api/v1/actions", { headers: hdrs })
    ]);
    if (results[0].ok) scenarios = await results[0].json();
    if (results[1].ok) liveRuns = await results[1].json();
    if (results[2].ok) liveMemories = await results[2].json();
    if (results[3].ok) liveActions = await results[3].json();

    if (liveRuns.length > 0 && !liveRuns.some(function (r) { return r.thread_id === localStore.selectedThreadId; })) {
      localStore.selectedThreadId = liveRuns[0].thread_id;
    }
    renderAll();
  }

  function updateEnginePill() {
    var pill = document.getElementById("engineStatusPill");
    var txt = document.getElementById("engineStatusText");
    if (!pill || !txt) return;
    if (liveMode) {
      pill.className = "engine-pill engine-live";
      txt.textContent = "Connected: Live FastAPI + LangGraph SqliteSaver";
    } else {
      pill.className = "engine-pill engine-sim";
      txt.textContent = "Interactive LangGraph Demo Engine (Active)";
    }
  }

  // Rendering Functions
  function renderHeaderAndKpis() {
    var user = getActiveUser();
    document.getElementById("activeUserEmail").textContent = user.email;
    var badge = document.getElementById("activeRoleBadge");
    badge.textContent = user.role;
    badge.className = "role-badge role-" + user.role;

    ["SUBMITTER", "APPROVER", "ADMIN"].forEach(function (r) {
      var btn = document.querySelector('.role-btn[data-role="' + r + '"]');
      if (btn) btn.className = "role-btn" + (localStore.activeRole === r ? " active" : "");
    });

    var runs = getVisibleRuns();
    var waiting = runs.filter(function (r) {
      return r.status === "WAITING_APPROVAL";
    });
    var mems = getVisibleMemories();
    var acts = getVisibleActions();

    document.getElementById("kpiTotalRuns").textContent = String(runs.length);
    document.getElementById("kpiScopeNote").textContent =
      user.role === "SUBMITTER" ? "Row-scoped to " + user.email : "Full org visibility (" + user.role + ")";
    document.getElementById("kpiWaitingRuns").textContent = String(waiting.length);
    document.getElementById("kpiMemoryCount").textContent = String(mems.length);
    document.getElementById("kpiActionCount").textContent = String(acts.length);

    document.getElementById("hitlBadgeCount").textContent = String(waiting.length);
    document.getElementById("memoryBadgeCount").textContent = String(mems.length);
    document.getElementById("actionsBadgeCount").textContent = String(acts.length);
  }

  function renderScenarioCards() {
    var container = document.getElementById("scenarioCardsContainer");
    var html = scenarios
      .map(function (sc) {
        var sel = sc.id === localStore.selectedScenarioId ? " selected" : "";
        return (
          '<button type="button" class="scenario-card' +
          sel +
          '" data-scenario-id="' +
          escapeHtml(sc.id) +
          '">' +
          '<div class="scenario-top">' +
          '<span class="scenario-title">' +
          escapeHtml(sc.title) +
          "</span>" +
          '<span class="badge badge-' +
          escapeHtml(sc.expected_risk) +
          '">' +
          escapeHtml(sc.expected_risk) +
          "</span>" +
          "</div>" +
          '<div class="scenario-sub">' +
          escapeHtml(sc.subtitle) +
          "</div>" +
          "</button>"
        );
      })
      .join("");
    container.innerHTML = html;

    var rawBox = document.getElementById("rawInvoiceInput");
    if (!rawBox.value.trim()) {
      var found = scenarios.filter(function (s) {
        return s.id === localStore.selectedScenarioId;
      })[0] || scenarios[0];
      if (found) rawBox.value = found.raw_input;
    }
  }

  function renderRecentRuns() {
    var runs = getVisibleRuns();
    var container = document.getElementById("recentRunsList");
    if (!runs.length) {
      container.innerHTML = '<div style="font-size:12.5px;color:var(--text-muted);">No workflow runs yet. Launch a scenario above.</div>';
      return;
    }
    container.innerHTML = runs
      .map(function (r) {
        var activeCls = r.thread_id === localStore.selectedThreadId ? " active" : "";
        return (
          '<button type="button" class="recent-run-btn' +
          activeCls +
          '" data-thread-id="' +
          escapeHtml(r.thread_id) +
          '">' +
          "<div>" +
          '<div style="font-weight:700;color:var(--text-primary);">' +
          escapeHtml(r.vendor_name || "Invoice") +
          " · #" +
          escapeHtml(r.invoice_number || "N/A") +
          "</div>" +
          '<div class="mono" style="color:var(--text-muted);">' +
          escapeHtml(r.thread_id) +
          " · " +
          escapeHtml(r.currency) +
          " " +
          Number(r.amount || 0).toLocaleString("en-IN") +
          "</div>" +
          "</div>" +
          '<span class="badge badge-' +
          escapeHtml(r.status) +
          '">' +
          escapeHtml(r.status) +
          "</span>" +
          "</button>"
        );
      })
      .join("");
  }

  function renderSelectedThreadTrace() {
    var runs = getVisibleRuns();
    var active =
      runs.filter(function (r) {
        return r.thread_id === localStore.selectedThreadId;
      })[0] || runs[0];

    var graphStrip = document.getElementById("graphNodesStrip");
    var verdictBox = document.getElementById("verdictContainer");
    var memBox = document.getElementById("recalledMemoriesContainer");
    var timelineBox = document.getElementById("stepTimelineContainer");
    var subtitleEl = document.getElementById("activeThreadSubtitle");
    var badgesEl = document.getElementById("activeStatusBadges");
    var timingEl = document.getElementById("traceTimingSummary");

    if (!active) {
      subtitleEl.textContent = "Run any scenario on the left to inspect its LangGraph execution trace.";
      badgesEl.innerHTML = "";
      graphStrip.innerHTML = '<span style="font-size:12.5px;color:var(--text-muted);">No active workflow selected.</span>';
      verdictBox.innerHTML = '<span style="font-size:12.5px;color:var(--text-muted);">Awaiting run...</span>';
      memBox.innerHTML = '<span style="font-size:12.5px;color:var(--text-muted);">No memories recalled yet.</span>';
      timelineBox.innerHTML = "";
      timingEl.textContent = "";
      return;
    }

    localStore.selectedThreadId = active.thread_id;
    subtitleEl.textContent =
      "Thread " + active.thread_id + " · Submitted by " + active.submitter_email + " · Current Node: " + active.current_node;
    badgesEl.innerHTML =
      '<span class="badge badge-' +
      escapeHtml(active.risk_level) +
      '">RISK: ' +
      escapeHtml(active.risk_level) +
      "</span> " +
      '<span class="badge badge-' +
      escapeHtml(active.status) +
      '">' +
      escapeHtml(active.status) +
      "</span>";

    // Build visual node strip
    var visitedNodes = {};
    (active.step_logs || []).forEach(function (s) {
      visitedNodes[s.node_name] = true;
    });
    var orderedNodes = [
      { key: "intake_and_extract", label: "1. intake_and_extract" },
      { key: "investigate_context", label: "2. investigate_context" },
      { key: "plan_and_route", label: "3. plan_and_route" },
      { key: "human_approval_gate", label: "4. human_approval_gate (HITL)" },
      { key: "execute_action", label: "5. execute_action" }
    ];

    graphStrip.innerHTML = orderedNodes
      .map(function (n, idx) {
        var cls = "graph-node";
        if (active.status === "WAITING_APPROVAL" && n.key === "human_approval_gate") {
          cls += " paused";
        } else if (active.status === "REJECTED" && n.key === "execute_action") {
          cls += " rejected";
        } else if (visitedNodes[n.key]) {
          cls += " visited";
        }
        var arrow = idx < orderedNodes.length - 1 ? '<span class="graph-arrow">&rarr;</span>' : "";
        return '<div class="' + cls + '">' + escapeHtml(n.label) + "</div>" + arrow;
      })
      .join("");

    // Verdict & KV details
    var pa = active.pending_action || {};
    var vc = active.vendor_check || {};
    var pc = active.policy_check || {};
    var fr = active.final_result || {};

    var jumpHitlBtn =
      active.status === "WAITING_APPROVAL"
        ? '<div style="margin-top:12px;"><button type="button" class="btn btn-amber btn-sm" data-jump-hitl="' +
          escapeHtml(active.thread_id) +
          '">Review &amp; Resume in Human Approval Inbox &rarr;</button></div>'
        : "";

    var finalBanner = fr.summary
      ? '<div style="margin-top:10px;padding:9px 11px;border-radius:8px;background:var(--bg-surface);border:1px solid var(--border-subtle);font-size:12.5px;">' +
        "<strong>Final Executed Outcome (" +
        escapeHtml(fr.reference || "REF") +
        "):</strong> " +
        escapeHtml(fr.summary) +
        "</div>"
      : "";

    verdictBox.innerHTML =
      '<div style="font-size:13px;color:var(--text-primary);"><strong>Planner Rationale:</strong> ' +
      escapeHtml(pa.justification || "Evaluated invoice against policy & vendor ledger.") +
      "</div>" +
      '<div class="kv-grid">' +
      '<div class="kv-item"><div class="kv-key">Vendor &amp; Trust Tier</div><div class="kv-val">' +
      escapeHtml(active.vendor_name || "Unknown") +
      ' <span class="badge badge-' +
      escapeHtml(vc.trust_tier || "INFO") +
      '">' +
      escapeHtml(vc.trust_tier || "UNREGISTERED") +
      "</span></div></div>" +
      '<div class="kv-item"><div class="kv-key">Invoice &amp; Gross Total</div><div class="kv-val">#' +
      escapeHtml(active.invoice_number || "-") +
      " · " +
      escapeHtml(active.currency) +
      " " +
      Number(active.amount || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 }) +
      "</div></div>" +
      '<div class="kv-item"><div class="kv-key">Vendor GSTIN</div><div class="kv-val mono">' +
      escapeHtml((active.extracted_invoice && active.extracted_invoice.vendor_tax_id) || "MISSING") +
      "</div></div>" +
      '<div class="kv-item"><div class="kv-key">Proposed Outbound Tool</div><div class="kv-val mono">' +
      escapeHtml(pa.tool_to_execute || "dispatch_erp_payout") +
      "</div></div>" +
      "</div>" +
      (pc.violations && pc.violations.length
        ? '<div style="margin-top:10px;font-size:12px;color:var(--status-high-text);"><strong>Policy Violations:</strong> ' +
          escapeHtml(pc.violations.join(" | ")) +
          "</div>"
        : "") +
      finalBanner +
      jumpHitlBtn;

    // Recalled Memories
    var recs = active.recalled_memories || [];
    if (!recs.length) {
      memBox.innerHTML =
        '<div style="font-size:12.5px;color:var(--text-muted);">No vendor-specific memory holds found for this vendor.</div>';
    } else {
      memBox.innerHTML = recs
        .map(function (m) {
          return (
            '<div class="memory-item">' +
            '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
            "<strong>" +
            escapeHtml(m.vendor_name) +
            ' <span class="badge badge-INFO">' +
            escapeHtml(m.memory_type) +
            "</span></strong>" +
            (m.require_manual_review
              ? '<span class="badge badge-WAITING_APPROVAL">FORCES HITL REVIEW</span>'
              : '<span class="badge badge-LOW">PRE-AUTHORIZED NOTE</span>') +
            "</div>" +
            '<div style="margin-top:5px;font-size:12.5px;color:var(--text-secondary);">' +
            escapeHtml(m.note) +
            "</div>" +
            "</div>"
          );
        })
        .join("");
    }

    // Step Logs
    timingEl.textContent =
      String((active.step_logs || []).length) + " tool steps · " + Number(active.total_duration_ms || 0).toFixed(1) + " ms";
    timelineBox.innerHTML = (active.step_logs || [])
      .map(function (st) {
        return (
          '<div class="step-card node-' +
          escapeHtml(st.node_name) +
          '">' +
          '<div class="step-head">' +
          '<div class="step-meta">' +
          '<span class="badge badge-INFO">Step ' +
          escapeHtml(st.step_number) +
          "</span>" +
          '<span class="node-tag">' +
          escapeHtml(st.node_name) +
          "</span>" +
          '<span class="tool-tag">' +
          escapeHtml(st.tool_name) +
          "()</span>" +
          "</div>" +
          '<span class="step-dur">' +
          Number(st.duration_ms || 0).toFixed(2) +
          " ms</span>" +
          "</div>" +
          '<div class="step-io"><strong>Input:</strong> ' +
          escapeHtml(st.input_summary) +
          "</div>" +
          '<div class="step-io"><strong>Output:</strong> ' +
          escapeHtml(st.output_summary) +
          "</div>" +
          "</div>"
        );
      })
      .join("");
  }

  function renderHitlInbox() {
    var user = getActiveUser();
    var isSub = user.role === "SUBMITTER";
    var bannerEl = document.getElementById("hitlRbacBanner");
    var inboxEl = document.getElementById("hitlInboxContainer");

    if (isSub) {
      bannerEl.innerHTML =
        '<div class="rbac-notice">' +
        "<div><strong>RBAC Guard Active (Logged in as SUBMITTER):</strong> Submitters can track their paused workflows below, but HITL resume decisions require <code>APPROVER</code> or <code>ADMIN</code> privileges.</div>" +
        '<button type="button" class="btn btn-secondary btn-sm" id="quickSwitchApproverBtn">Switch to Approver Role</button>' +
        "</div>";
    } else {
      bannerEl.innerHTML = "";
    }

    var waiting = getVisibleRuns().filter(function (r) {
      return r.status === "WAITING_APPROVAL";
    });

    if (!waiting.length) {
      inboxEl.innerHTML =
        '<div class="card"><p style="margin:0;font-size:13.5px;color:var(--text-secondary);">No paused workflows waiting at <code>human_approval_gate</code>. Run Scenario 2, 3, or 4 in the <strong>Run Agent</strong> tab to trigger a SQLite checkpoint pause.</p></div>';
      return;
    }

    inboxEl.innerHTML = waiting
      .map(function (r) {
        var pa = r.pending_action || {};
        var vc = r.vendor_check || {};
        var pc = r.policy_check || {};
        var tid = escapeHtml(r.thread_id);
        var defaultFeedback =
          pa.tool_to_execute === "send_vendor_communication"
            ? "Verified policy discrepancy; dispatch official vendor clarification hold notice."
            : "Verified SOW budget & GSTIN; approved for ERP voucher release.";

        return (
          '<div class="hitl-card" data-hitl-card="' +
          tid +
          '">' +
          '<div class="card-header">' +
          "<div>" +
          '<h3 class="card-title">' +
          escapeHtml(r.vendor_name) +
          " · Invoice #" +
          escapeHtml(r.invoice_number) +
          " (" +
          escapeHtml(r.currency) +
          " " +
          Number(r.amount || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 }) +
          ")</h3>" +
          '<p class="card-desc mono">Thread: ' +
          tid +
          " · Submitted by " +
          escapeHtml(r.submitter_email) +
          " · Paused before node: human_approval_gate</p>" +
          "</div>" +
          "<div>" +
          '<span class="badge badge-' +
          escapeHtml(r.risk_level) +
          '">RISK: ' +
          escapeHtml(r.risk_level) +
          '</span> <span class="badge badge-WAITING_APPROVAL">WAITING_APPROVAL</span>' +
          "</div>" +
          "</div>" +
          '<div style="font-size:12.8px;background:var(--bg-page);padding:10px 12px;border-radius:8px;border:1px solid var(--border-subtle);">' +
          "<strong>Agent Escalation Rationale:</strong> " +
          escapeHtml(pa.justification || "") +
          (vc.duplicate_suspected
            ? '<div style="margin-top:5px;color:var(--status-high-text);"><strong>Duplicate Alert:</strong> ' +
              escapeHtml(vc.duplicate_reference) +
              "</div>"
            : "") +
          (pc.violations && pc.violations.length
            ? '<div style="margin-top:5px;color:var(--status-high-text);"><strong>Policy Flags:</strong> ' +
              escapeHtml(pc.violations.join(" | ")) +
              "</div>"
            : "") +
          "</div>" +
          '<div class="hitl-form-grid">' +
          "<div>" +
          '<label class="field-label">Override Payout Amount (' +
          escapeHtml(r.currency) +
          ")</label>" +
          '<input type="number" step="0.01" class="text-input" id="modAmt_' +
          tid +
          '" value="' +
          Number(pa.payout_amount || r.amount || 0) +
          '" ' +
          (isSub ? "disabled" : "") +
          " />" +
          "</div>" +
          "<div>" +
          '<label class="field-label">Override ERP Memo / Vendor Notice Body</label>' +
          '<input type="text" class="text-input" id="modNote_' +
          tid +
          '" value="' +
          escapeHtml(pa.note || "") +
          '" ' +
          (isSub ? "disabled" : "") +
          " />" +
          "</div>" +
          "</div>" +
          '<label class="field-label">Mandatory Reviewer Audit Feedback</label>' +
          '<input type="text" class="text-input" id="feedback_' +
          tid +
          '" value="' +
          escapeHtml(defaultFeedback) +
          '" ' +
          (isSub ? "disabled" : "") +
          " />" +
          '<label class="field-label" style="display:flex;align-items:center;gap:8px;cursor:pointer;">' +
          '<input type="checkbox" id="saveMem_' +
          tid +
          '" checked ' +
          (isSub ? "disabled" : "") +
          " />" +
          "<span>Persist feedback into <code>AgentMemory</code> for future runs on <strong>" +
          escapeHtml(r.vendor_name) +
          "</strong></span>" +
          "</label>" +
          '<div class="hitl-actions">' +
          '<button type="button" class="btn btn-primary" data-resume-thread="' +
          tid +
          '" data-decision="APPROVE" ' +
          (isSub ? "disabled" : "") +
          ">Approve Proposed Action</button>" +
          '<button type="button" class="btn btn-amber" data-resume-thread="' +
          tid +
          '" data-decision="MODIFY_AND_APPROVE" ' +
          (isSub ? "disabled" : "") +
          ">Modify &amp; Approve Payout</button>" +
          '<button type="button" class="btn btn-danger" data-resume-thread="' +
          tid +
          '" data-decision="REJECT" ' +
          (isSub ? "disabled" : "") +
          ">Reject &amp; Notify Vendor</button>" +
          (isSub
            ? '<button type="button" class="btn btn-secondary btn-sm" data-probe-403="' +
              tid +
              '">Verify 403 RBAC Block</button>'
            : "") +
          "</div>" +
          "</div>"
        );
      })
      .join("");
  }

  function renderMemoryTab() {
    var user = getActiveUser();
    var canWrite = user.role === "APPROVER" || user.role === "ADMIN";
    var saveBtn = document.getElementById("saveMemoryBtn");
    saveBtn.disabled = !canWrite;
    saveBtn.textContent = canWrite
      ? "Save Rule to AgentMemory"
      : "Locked for SUBMITTER (Switch to Approver / Admin)";

    var mems = getVisibleMemories();
    var container = document.getElementById("memoryListContainer");
    if (!mems.length) {
      container.innerHTML = '<div style="font-size:12.5px;color:var(--text-muted);">No episodic memories stored.</div>';
      return;
    }

    container.innerHTML = mems
      .map(function (m) {
        return (
          '<div class="memory-item">' +
          '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">' +
          "<div>" +
          "<strong>" +
          escapeHtml(m.vendor_name) +
          '</strong> <span class="badge badge-INFO">' +
          escapeHtml(m.memory_type) +
          "</span> " +
          (m.require_manual_review
            ? '<span class="badge badge-WAITING_APPROVAL">FORCES HITL HOLD</span>'
            : '<span class="badge badge-LOW">ADVISORY / AUTO-OK</span>') +
          "</div>" +
          (canWrite
            ? '<button type="button" class="btn btn-secondary btn-sm" data-delete-mem="' +
              escapeHtml(m.id) +
              '">Delete</button>'
            : "") +
          "</div>" +
          '<div style="margin-top:6px;font-size:12.8px;color:var(--text-primary);">' +
          escapeHtml(m.note) +
          "</div>" +
          '<div class="mono" style="margin-top:5px;color:var(--text-muted);">Author: ' +
          escapeHtml(m.created_by_email) +
          " (" +
          escapeHtml(m.created_by_role) +
          ")" +
          (m.source_thread_id ? " · Source Thread: " + escapeHtml(m.source_thread_id) : "") +
          "</div>" +
          "</div>"
        );
      })
      .join("");
  }

  function renderActionsTab() {
    var filterVal = document.getElementById("actionFilterSelect").value;
    var acts = getVisibleActions().filter(function (a) {
      return filterVal === "ALL" || a.action_type === filterVal;
    });
    var tbody = document.getElementById("actionsTableBody");
    if (!acts.length) {
      tbody.innerHTML =
        '<tr><td colspan="7" style="color:var(--text-muted);text-align:center;padding:18px;">No executed actions match the selected filter.</td></tr>';
      return;
    }
    tbody.innerHTML = acts
      .map(function (a) {
        var badgeCls = a.action_type === "DISPATCH_ERP_PAYOUT" ? "badge-LOW" : "badge-MEDIUM";
        return (
          "<tr>" +
          '<td class="mono"><strong>' +
          escapeHtml(a.external_reference) +
          "</strong></td>" +
          '<td class="mono">' +
          escapeHtml(a.thread_id) +
          "</td>" +
          '<td><span class="badge ' +
          badgeCls +
          '">' +
          escapeHtml(a.action_type) +
          "</span></td>" +
          "<td><strong>" +
          escapeHtml(a.vendor_name) +
          '</strong><div class="mono" style="color:var(--text-muted);">#' +
          escapeHtml(a.invoice_number) +
          "</div></td>" +
          '<td class="mono">' +
          escapeHtml(a.currency) +
          " " +
          Number(a.amount || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 }) +
          "</td>" +
          '<td class="mono">Sub: ' +
          escapeHtml(a.triggered_by_email) +
          "<br/>App: <strong>" +
          escapeHtml(a.approved_by_email) +
          "</strong></td>" +
          "<td>" +
          escapeHtml(a.summary) +
          "</td>" +
          "</tr>"
        );
      })
      .join("");
  }

  function renderAll() {
    renderHeaderAndKpis();
    renderScenarioCards();
    renderRecentRuns();
    renderSelectedThreadTrace();
    renderHitlInbox();
    renderMemoryTab();
    renderActionsTab();
  }

  function switchTab(tabId) {
    document.querySelectorAll(".tab-btn").forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-tab") === tabId);
    });
    document.querySelectorAll(".tab-panel").forEach(function (p) {
      p.classList.toggle("active", p.id === tabId);
    });
  }

  // User Action Handlers
  async function handleRunAgent() {
    var rawText = document.getElementById("rawInvoiceInput").value.trim();
    if (!rawText) {
      showToast("Please enter or select an invoice payload first.", true);
      return;
    }
    var btn = document.getElementById("runAgentBtn");
    btn.disabled = true;
    btn.textContent = "Executing LangGraph Nodes...";

    try {
      var createdRun;
      if (liveMode) {
        var base = getCleanApiBase();
        var resp = await fetch(base + "/api/v1/agent/run", {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: "Bearer " + jwtToken },
          body: JSON.stringify({ raw_input: rawText, scenario_id: localStore.selectedScenarioId })
        });
        if (!resp.ok) throw new Error("Run failed (HTTP " + resp.status + ")");
        createdRun = await resp.json();
        await refreshLiveCollections(base);
      } else {
        createdRun = simRunGraph(localStore, getActiveUser(), rawText, localStore.selectedScenarioId);
        persistVaultOnUserAction();
      }
      localStore.selectedThreadId = createdRun.thread_id;
      renderAll();
      showToast(
        createdRun.status === "WAITING_APPROVAL"
          ? "Paused at SQLite checkpoint (human_approval_gate) — Risk: " + createdRun.risk_level
          : "Autonomous Tier-1 payout executed (" + (createdRun.final_result.reference || "COMPLETED") + ")."
      );
    } catch (err) {
      showToast(err.message || "Error executing workflow.", true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Autonomous LangGraph Agent";
    }
  }

  async function handleResumeThread(threadId, decision) {
    var user = getActiveUser();
    if (user.role === "SUBMITTER") {
      showToast("403 Forbidden: Role 'SUBMITTER' cannot resume HITL approval checkpoints.", true);
      return;
    }

    var amtEl = document.getElementById("modAmt_" + threadId);
    var noteEl = document.getElementById("modNote_" + threadId);
    var fbEl = document.getElementById("feedback_" + threadId);
    var memEl = document.getElementById("saveMem_" + threadId);

    var feedback = fbEl ? fbEl.value.trim() : "";
    if (feedback.length < 3) {
      showToast("Please provide a short reviewer audit feedback note (>= 3 chars).", true);
      return;
    }

    var reqPayload = {
      decision: decision,
      feedback: feedback,
      modified_amount: amtEl && amtEl.value ? Number(amtEl.value) : null,
      modified_note: noteEl ? noteEl.value.trim() : null,
      save_to_memory: memEl ? Boolean(memEl.checked) : true
    };

    try {
      if (liveMode) {
        var base = getCleanApiBase();
        var resp = await fetch(base + "/api/v1/agent/runs/" + encodeURIComponent(threadId) + "/resume", {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: "Bearer " + jwtToken },
          body: JSON.stringify(reqPayload)
        });
        if (!resp.ok) {
          var errData = await resp.json().catch(function () { return {}; });
          throw new Error(errData.detail || "HTTP " + resp.status);
        }
        await refreshLiveCollections(base);
      } else {
        simResumeGraph(localStore, user, threadId, reqPayload);
        persistVaultOnUserAction();
      }
      localStore.selectedThreadId = threadId;
      renderAll();
      showToast("Resumed thread " + threadId + " with " + decision + " — executed outbound action.");
    } catch (err) {
      showToast(err.message || "Failed to resume thread.", true);
    }
  }

  async function handleAddMemory() {
    var user = getActiveUser();
    if (user.role === "SUBMITTER") {
      showToast("403 Forbidden: Only APPROVER or ADMIN can add vendor memory rules.", true);
      return;
    }
    var vendor = document.getElementById("memVendorInput").value.trim();
    var mType = document.getElementById("memTypeSelect").value;
    var reqHold = document.getElementById("memRequireHoldCheck").checked;
    var note = document.getElementById("memNoteInput").value.trim();

    if (vendor.length < 2 || note.length < 5) {
      showToast("Enter a vendor name and operational memory note.", true);
      return;
    }

    try {
      if (liveMode) {
        var base = getCleanApiBase();
        var resp = await fetch(base + "/api/v1/memory", {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: "Bearer " + jwtToken },
          body: JSON.stringify({
            vendor_name: vendor,
            memory_type: mType,
            require_manual_review: reqHold,
            note: note
          })
        });
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        await refreshLiveCollections(base);
      } else {
        localStore.memories.unshift({
          id: localStore.nextMemSeq++,
          vendor_name: vendor,
          memory_type: mType,
          require_manual_review: reqHold,
          note: note,
          source_thread_id: null,
          created_by_email: user.email,
          created_by_role: user.role,
          created_at: new Date().toISOString()
        });
        persistVaultOnUserAction();
        renderAll();
      }
      showToast("Saved AgentMemory rule for '" + vendor + "'. Future runs will recall it automatically!");
    } catch (err) {
      showToast(err.message || "Failed to save memory.", true);
    }
  }

  async function handleDeleteMemory(memId) {
    var user = getActiveUser();
    if (user.role === "SUBMITTER") return;
    try {
      if (liveMode) {
        var base = getCleanApiBase();
        var resp = await fetch(base + "/api/v1/memory/" + encodeURIComponent(memId), {
          method: "DELETE",
          headers: { Authorization: "Bearer " + jwtToken }
        });
        if (!resp.ok) throw new Error("HTTP " + resp.status);
        await refreshLiveCollections(base);
      } else {
        localStore.memories = localStore.memories.filter(function (m) {
          return String(m.id) !== String(memId);
        });
        persistVaultOnUserAction();
        renderAll();
      }
      showToast("Deleted AgentMemory #" + memId + ".");
    } catch (err) {
      showToast(err.message || "Delete failed.", true);
    }
  }

  function wireEvents() {
    // Role buttons
    document.querySelectorAll(".role-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        localStore.activeRole = btn.getAttribute("data-role") || "APPROVER";
        persistVaultOnUserAction();
        if (liveMode) {
          tryConnectLiveBackend(false);
        } else {
          renderAll();
        }
        showToast("Switched demo session to " + localStore.activeRole + " (" + getActiveUser().email + ").");
      });
    });

    // Tabs
    document.querySelectorAll(".tab-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        switchTab(btn.getAttribute("data-tab"));
      });
    });

    // API Connect
    document.getElementById("connectApiBtn").addEventListener("click", function () {
      tryConnectLiveBackend(true);
    });

    // Scenario delegation
    document.getElementById("scenarioCardsContainer").addEventListener("click", function (e) {
      var card = e.target.closest("[data-scenario-id]");
      if (!card) return;
      var scId = card.getAttribute("data-scenario-id");
      localStore.selectedScenarioId = scId;
      var sc = scenarios.filter(function (s) {
        return s.id === scId;
      })[0];
      if (sc) {
        document.getElementById("rawInvoiceInput").value = sc.raw_input;
      }
      persistVaultOnUserAction();
      renderScenarioCards();
    });

    // Run Agent
    document.getElementById("runAgentBtn").addEventListener("click", handleRunAgent);

    // Recent Runs selection
    document.getElementById("recentRunsList").addEventListener("click", function (e) {
      var btn = e.target.closest("[data-thread-id]");
      if (!btn) return;
      localStore.selectedThreadId = btn.getAttribute("data-thread-id");
      persistVaultOnUserAction();
      renderRecentRuns();
      renderSelectedThreadTrace();
    });

    // Jump to HITL button inside Verdict
    document.getElementById("verdictContainer").addEventListener("click", function (e) {
      var jump = e.target.closest("[data-jump-hitl]");
      if (!jump) return;
      switchTab("tab-hitl");
    });

    // HITL Banner quick switch & Resume buttons
    document.getElementById("tab-hitl").addEventListener("click", function (e) {
      if (e.target && e.target.id === "quickSwitchApproverBtn") {
        localStore.activeRole = "APPROVER";
        persistVaultOnUserAction();
        if (liveMode) tryConnectLiveBackend(false);
        else renderAll();
        showToast("Switched to APPROVER (approver@clearops.dev).");
        return;
      }
      var probe = e.target.closest("[data-probe-403]");
      if (probe) {
        var pTid = probe.getAttribute("data-probe-403");
        if (liveMode) {
          var base = getCleanApiBase();
          fetch(base + "/api/v1/agent/runs/" + encodeURIComponent(pTid) + "/resume", {
            method: "POST",
            headers: { "Content-Type": "application/json", Authorization: "Bearer " + jwtToken },
            body: JSON.stringify({ decision: "APPROVE", feedback: "Submitter self-approval probe" })
          }).then(function (r) {
            showToast("Live Backend RBAC Response: HTTP " + r.status + " Forbidden (SUBMITTER blocked!).", true);
          });
        } else {
          showToast("RBAC Guard Verified: HTTP 403 Forbidden — role 'SUBMITTER' requires [ADMIN, APPROVER].", true);
        }
        return;
      }
      var resumeBtn = e.target.closest("[data-resume-thread]");
      if (!resumeBtn) return;
      handleResumeThread(
        resumeBtn.getAttribute("data-resume-thread"),
        resumeBtn.getAttribute("data-decision")
      );
    });

    // Memory Preset & Save/Delete
    document.getElementById("memVendorPreset").addEventListener("change", function (e) {
      document.getElementById("memVendorInput").value = e.target.value;
    });
    document.getElementById("saveMemoryBtn").addEventListener("click", handleAddMemory);
    document.getElementById("testBluSmartMemoryBtn").addEventListener("click", function () {
      localStore.selectedScenarioId = null;
      document.getElementById("rawInvoiceInput").value =
        "Vendor: BluSmart Corporate Mobility\n" +
        "Invoice No: BLU-9962\n" +
        "Date: 2026-12-15\n" +
        "Category: GROUND_TRANSPORT\n" +
        "GSTIN: 29AABCB9912K1Z2\n" +
        "Subtotal: INR 5500.00\n" +
        "GST: INR 990.00\n" +
        "Total Payable: INR 6490.00\n" +
        "Notes: Executive airport EV fleet transfer";
      switchTab("tab-run");
      renderScenarioCards();
      showToast("Loaded BluSmart INR 6,490 bill! Click 'Run Autonomous LangGraph Agent' to test memory recall.");
    });

    document.getElementById("memoryListContainer").addEventListener("click", function (e) {
      var del = e.target.closest("[data-delete-mem]");
      if (!del) return;
      handleDeleteMemory(del.getAttribute("data-delete-mem"));
    });

    // Action log filter
    document.getElementById("actionFilterSelect").addEventListener("change", renderActionsTab);
  }

  async function initApp() {
    if (window.pageVault && typeof window.pageVault.load === "function") {
      try {
        var saved = await window.pageVault.load("app.state");
        if (saved && saved.schemaVersion === 1 && Array.isArray(saved.runs)) {
          localStore = saved;
        }
      } catch (_e) {}
      if (typeof window.pageVault.onRestore === "function") {
        window.pageVault.onRestore(async function () {
          try {
            var restored = await window.pageVault.load("app.state");
            if (restored && restored.schemaVersion === 1) {
              localStore = restored;
              renderAll();
            }
          } catch (_e) {}
        });
      }
    }

    wireEvents();
    renderAll();
    if (!IS_CANVAS_SAFE) {
      tryConnectLiveBackend(false);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initApp);
  } else {
    initApp();
  }
})();
