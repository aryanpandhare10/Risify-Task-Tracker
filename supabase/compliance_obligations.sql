-- ============================================================
-- Compliance > DFSA / DIFC view: regulatory obligations register.
-- Run AFTER compliance.sql, in Supabase: SQL Editor -> New query -> paste -> Run.
-- Safe to re-run: columns/tables are added only if missing, and seed rows are
-- matched by their code, so nothing is duplicated or overwritten twice.
--
-- 1) compliance_items gains: regulator, rule reference, what "compliant" means
--    for the firm's category, the evidence that proves it, and a kind:
--      deadline  - a dated filing / payment / renewal (may recur)
--      condition - something that must hold at all times, checked periodically
--      event     - a rule triggered by an event (e.g. cyber incident -> 72h)
-- 2) compliance_item_history: one row each time an obligation is completed or
--    checked, with the outcome (on time / late / met / not met).
-- 3) Seed for Analah (DIFC) Limited (DFSA Category 4 + DIFC laws). References
--    were checked against the DFSA rulebook (GEN v72, PIB v54, AML v30) and the
--    DIFC law PDFs. Financial year end assumed 31 December.
-- ============================================================

alter table compliance_items
  add column if not exists code           text,
  add column if not exists regulator      text,
  add column if not exists rule_ref       text,
  add column if not exists condition      text,
  add column if not exists evidence       text,
  add column if not exists kind           text not null default 'deadline',
  add column if not exists response_days  int,
  add column if not exists response_basis text;

alter table compliance_items drop constraint if exists compliance_items_kind_check;
alter table compliance_items add constraint compliance_items_kind_check
  check (kind in ('deadline', 'condition', 'event'));
create unique index if not exists uq_compliance_items_code on compliance_items(entity_id, code) where code is not null;

create table if not exists compliance_item_history (
  id           uuid primary key default gen_random_uuid(),
  item_id      uuid not null references compliance_items(id) on delete cascade,
  due_date     date,
  done_on      date,
  outcome      text not null check (outcome in ('on_time', 'late', 'met', 'not_met', 'recorded')),
  note         text,
  recorded_by  uuid references profiles(id),
  created_at   timestamptz not null default now()
);
create index if not exists idx_compliance_history_item on compliance_item_history(item_id);

alter table compliance_item_history enable row level security;
drop policy if exists "compliance_item_history_all" on compliance_item_history;
create policy "compliance_item_history_all" on compliance_item_history for all to authenticated
  using (is_compliance_user()) with check (is_compliance_user());
grant select, insert, update, delete on public.compliance_item_history to authenticated;

-- ---------------------------------------------------------------
-- Seed: Analah (DIFC) Limited
-- ---------------------------------------------------------------
do $$
declare
  e uuid;
  r record;
begin
  select id into e from compliance_entities where name = 'Analah (DIFC) Limited' limit 1;
  if e is null then
    raise notice 'Analah (DIFC) Limited not found - seed skipped.';
    return;
  end if;

  -- (a) Tag the items that already exist in the calendar --------------------
  update compliance_items set code = 'DFSA-PII', regulator = 'DFSA', frequency = coalesce(frequency, 'annually'),
    rule_ref = 'PIB 6.12',
    condition = 'Cover in force at all times with at least US$1 million indemnity per year (PIB 6.12.4(b)), from an insurer rated Credit Quality Grade 3 or better, covering legal defence costs and claims from the last 4 years. A copy of the cover for the next 12 months goes to the DFSA at least annually; material changes are notified.',
    evidence = 'Policy schedule, insurer rating, proof the copy was sent to the DFSA'
  where entity_id = e and parent_id is null and particulars = 'PI Indemnity' and code is null;

  update compliance_items set code = 'DIFC-LIC', regulator = 'DIFC Registrar', frequency = coalesce(frequency, 'annually'),
    rule_ref = 'Operating Law Art. 9(9)-(11); Operating Regs 2.9',
    condition = 'Licence renewed on or before expiry. After a 30-day grace period an automatic US$25,000 fine applies. Annual fee paid no later than 30 days after expiry.',
    evidence = 'Renewed licence, fee receipt'
  where entity_id = e and parent_id is null and particulars = 'Business License / Membership Certificate' and code is null;

  update compliance_items set code = 'DIFC-EST', regulator = 'DIFC Government Services', frequency = coalesce(frequency, 'annually'),
    condition = 'Establishment card valid at all times (needed for employee visas).',
    evidence = 'Renewed establishment card'
  where entity_id = e and parent_id is null and particulars = 'E-Establishment' and code is null;

  update compliance_items set code = 'DIFC-OFFICE', regulator = 'DIFC Registrar', frequency = coalesce(frequency, 'annually'),
    rule_ref = 'Operating Law Art. 13; Operating Regs 5.1',
    condition = 'A registered office in the DIFC under a valid lease at all times, and the principal business carried on in the DIFC (Art. 13(3)). Office changes notified within 30 days.',
    evidence = 'Signed lease or renewal'
  where entity_id = e and parent_id is null and particulars = 'Office Agreement' and code is null;

  update compliance_items set regulator = 'Landlord (DIFC Investments)', frequency = coalesce(frequency, 'one_time'),
    condition = 'Paid by the due date (keeps the registered-office lease valid).',
    evidence = 'Payment receipt'
  where entity_id = e and parent_id is null and particulars like 'Rent Due to DIFC investments%' and regulator is null;

  update compliance_items set regulator = 'DFSA', frequency = coalesce(frequency, 'one_time'),
    rule_ref = 'PIB 2.3.4, 2.3.5, 2.3.8(2); App2 Table 1',
    condition = 'Filed on EPRS within one month after the quarter ends, with Form B100 signed by one DFSA-approved officer. Signed B100 and the return kept for 6 years.',
    evidence = 'EPRS submission receipt, signed Form B100'
  where entity_id = e and parent_id is null and particulars in ('PIB - Q1 Jan to Mar', 'PIB - Q2 Apr to June', 'PIB - Q3 July to Sept')
    and regulator is null;

  -- The Q4 row becomes the rolling quarterly return (due one month after quarter end).
  update compliance_items set code = 'DFSA-QRET', regulator = 'DFSA', category = 'Compliances',
    particulars = 'Quarterly prudential return (EPRS) + Form B100', frequency = 'quarterly',
    due_date = '2027-01-31', reminder_days = 21,
    rule_ref = 'PIB 2.3.4, 2.3.5, 2.3.8(2); App2 Table 1',
    condition = 'Filed on EPRS within one month after each quarter ends (31 Jan, 30 Apr, 31 Jul, 31 Oct), with Form B100 signed by one DFSA-approved officer. Signed B100 and the return kept for 6 years.',
    evidence = 'EPRS submission receipt, signed Form B100',
    remarks = concat_ws(' ', remarks, 'Due date corrected from 31-Mar-2027: PIB 2.3.8(2) requires quarterly returns within one month after the quarter, so the Oct-Dec 2026 return is due 31-Jan-2027.')
  where entity_id = e and parent_id is null and particulars = 'PIB - Q4 Oct to Dec' and code is null;

  update compliance_items set code = 'UAE-CT', regulator = 'UAE FTA', frequency = 'annually',
    condition = 'Corporate tax return filed and tax paid by the due date (9 months after the tax period ends).',
    evidence = 'EmaraTax submission receipt, payment proof'
  where entity_id = e and parent_id is null and particulars = 'Corporate tax Filing date' and code is null;

  update compliance_items set code = 'DIFC-AFD', regulator = 'DIFC Registrar', frequency = 'annually',
    condition = 'Annual financial data submitted on the DIFC Client Portal by the due date.',
    evidence = 'Portal submission receipt'
  where entity_id = e and parent_id is null and particulars = 'DIFC Annual Financial Data' and code is null;

  update compliance_items set code = 'UAE-CRS', regulator = 'UAE MoF (FATCA/CRS)', frequency = coalesce(frequency, 'annually'),
    rule_ref = 'DIFC Common Reporting Standard Law No. 2 of 2018',
    condition = 'Annual FATCA and CRS reports (nil reports if nothing to report) submitted on the MoF portal by the deadline.',
    evidence = 'Portal submission receipts'
  where entity_id = e and parent_id is null and particulars = 'FATCA & CRS' and code is null;

  update compliance_items set regulator = 'UAE MoF (FATCA/CRS)'
  where entity_id = e and parent_id is null and particulars = 'FATCA & CRS MOF' and regulator is null;

  -- Filings already marked done in the calendar: keep that as history, then roll to the next cycle.
  for r in select id, due_date from compliance_items
           where entity_id = e and code in ('UAE-CT', 'DIFC-AFD') and status = 'done' and due_date is not null loop
    insert into compliance_item_history (item_id, due_date, done_on, outcome, note)
    values (r.id, r.due_date, null, 'recorded', 'Marked done in the original calendar; filing date not recorded.');
    update compliance_items set status = 'pending', due_date = (r.due_date + interval '1 year')::date where id = r.id;
  end loop;

  -- (b) New obligations -------------------------------------------------------
  create temp table _seed (
    code text, regulator text, category text, particulars text, kind text, frequency text,
    due_date date, reminder_days int, rule_ref text, condition text, evidence text,
    response_days int, response_basis text, sort_order int
  ) on commit drop;

  insert into _seed values
  -- DFSA: dated filings
  ('DFSA-ARET', 'DFSA', 'Compliances', 'Annual prudential return (EPRS) + Form B100', 'deadline', 'annually',
   '2027-04-30', 45, 'PIB 2.3.4, 2.3.8(1); App2 Table 1',
   'Filed within 4 months of the financial year end, with Form B100 signed by two officers (Director, Partner or DFSA-approved individual).',
   'EPRS submission receipt, signed Form B100', null, null, 40),
  ('DFSA-AUD', 'DFSA', 'Compliances', 'Auditor''s reports to DFSA (Financial Statements + Regulatory Returns)', 'deadline', 'annually',
   '2027-04-30', 60, 'GEN 8.6.1, 8.6.2',
   'Auditor engaged in writing to report on the financial statements (ISA) and the regulatory returns; both reports submitted within 4 months of the financial year end.',
   'Audited financial statements, both auditor''s reports, engagement letter, submission receipt', null, null, 41),
  ('DFSA-CTRL', 'DFSA', 'Compliances', 'Annual report on Controllers', 'deadline', 'annually',
   '2027-04-30', 30, 'GEN 11.8.12',
   'Submitted within 4 months of the financial year end, giving each Controller''s name and % holding (a group structure chart is acceptable).',
   'Report or structure chart, submission receipt', null, null, 42),
  ('DFSA-AMLR', 'DFSA', 'Compliances', 'Annual AML Return (DFSA ePortal)', 'deadline', 'annually',
   '2027-09-30', 45, 'AML 14.5.1',
   'Submitted on the DFSA ePortal by 30 September, covering 1 August of the previous year to 31 July.',
   'ePortal submission receipt', null, null, 43),
  ('DFSA-FEE', 'DFSA', 'Compliances', 'DFSA annual fee', 'deadline', 'annually',
   null, 30, 'DFSA Fees module (FER) - not in the supplied rulebook',
   'Paid by the date on the DFSA invoice. Enter the due date from the invoice.',
   'DFSA invoice and payment receipt', null, null, 44),
  -- DFSA: standing conditions and internal reviews
  ('DFSA-CAP', 'DFSA', 'Compliances', 'Capital and liquidity check', 'condition', 'monthly',
   '2026-12-31', 7, 'PIB 3.5, 3.6, 3.2 (notifications)',
   'Category 4 Base Capital Requirement is US$30,000 (PIB 3.6). CET1 capital of at least US$30,000 and liquid assets exceeding US$30,000 at all times. If Capital Resources fall below 120% of the Capital Requirement (US$36,000), notify the DFSA immediately and confirm in writing.',
   'Month-end capital resources calculation, bank statements', null, null, 45),
  ('DFSA-AMLT', 'DFSA', 'Compliances', 'AML training for all relevant staff', 'deadline', 'annually',
   null, 30, 'AML 12.1 (Guidance 2: at least annually for Authorised Firms)',
   'Every relevant employee trained at least once a year on AML law, the firm''s procedures and spotting suspicious activity. Enter the date the next round is due.',
   'Training material, attendance records', null, null, 46),
  ('DFSA-CYB', 'DFSA', 'Compliances', 'Cyber risk management framework review', 'deadline', 'annually',
   null, 30, 'GEN 5.5',
   'Framework reviewed at least annually to keep it appropriate, effective and up to date. Enter the date the next review is due.',
   'Review paper and board/management approval', null, null, 47),
  -- DFSA: event rules
  ('EV-CYBER', 'DFSA', 'Event rules', 'Material cyber incident: notify the DFSA', 'event', null,
   null, 0, 'GEN 5.5.19', 'Notify the DFSA no later than 72 hours after becoming aware.', 'Incident log, DFSA notification', 3, 'after becoming aware', 60),
  ('EV-CAP120', 'DFSA', 'Event rules', 'Capital below 120% of requirement: notify the DFSA', 'event', null,
   null, 0, 'PIB 3.2 (notifications)', 'Notify the DFSA immediately and confirm in writing.', 'Capital calculation, DFSA notification', 0, 'immediately', 61),
  ('EV-AIWD', 'DFSA', 'Event rules', 'Authorised Individual leaves: withdrawal notice to the DFSA', 'event', null,
   null, 0, 'GEN 11.7', 'Withdrawal notified within 7 days of the person ceasing to be employed.', 'Form and submission receipt', 7, 'after the person leaves', 62),
  ('EV-PII', 'DFSA', 'Event rules', 'Material change to PI cover (level, renewal, termination): notify the DFSA', 'event', null,
   null, 0, 'PIB 6.12.2(c)', 'Notify the DFSA of the change; no fixed number of days in the rule, so do it promptly.', 'Notification to the DFSA', null, 'promptly (enter a target date)', 63),
  ('EV-CTRL', 'DFSA', 'Event rules', 'Change in control: DFSA approval before completion', 'event', null,
   null, 0, 'GEN 11.8', 'The acquirer applies before the change; the DFSA has up to 90 days to decide. Do not complete before approval.', 'Application, DFSA approval', null, 'before the change (enter the planned date)', 64),
  ('EV-SAR', 'DFSA', 'Event rules', 'Suspicious activity: SAR to the FIU (goAML), then notify the DFSA', 'event', null,
   null, 0, 'AML 13.3', 'File the SAR without delay, then notify the DFSA immediately after.', 'goAML receipt, DFSA notification', 0, 'without delay', 65),
  -- DIFC: dated obligations
  ('DIFC-CONF', 'DIFC Registrar', 'Compliances', 'Confirmation Statement (annual return)', 'deadline', 'annually',
   (select due_date from compliance_items where entity_id = e and code = 'DIFC-LIC'), 30, 'Operating Law Art. 16; Operating Regs 5.2',
   'Filed every year together with the licence renewal. Automatic US$10,000 fine if not filed; US$10,000 for incorrect content.',
   'Filed Confirmation Statement', null, null, 50),
  ('DIFC-DPREG', 'DIFC Data Protection Commissioner', 'Compliances', 'Data protection notification renewal', 'deadline', 'annually',
   null, 30, 'DP Regs 3.2.1(b); DP Law Art. 14(7)',
   'Renewed on each anniversary of the first notification (USD 500 fee) and kept accurate. Enter the anniversary date from the registration certificate.',
   'Registration certificate, renewal receipt', null, null, 51),
  ('DIFC-DPO', 'DIFC Data Protection Commissioner', 'Compliances', 'DPO annual assessment', 'deadline', 'annually',
   null, 30, 'DP Law Art. 19; DP Regs 4.1',
   'Only if a DPO is required (systematic High Risk Processing). Submitted on the DIFC Client Portal by the date the Commissioner publishes.',
   'Assessment and portal receipt', null, null, 52),
  ('DIFC-DEWS', 'DIFC Employment (DEWS)', 'Compliances', 'DEWS contributions', 'deadline', 'monthly',
   '2026-12-21', 7, 'Employment Law Art. 66(7), (8), (17)',
   'Contributions for every eligible employee paid by the 21st of the following month. Fine up to US$2,000 per employee for each breach.',
   'DEWS contribution statement, payment proof', null, null, 53),
  ('DIFC-PAY', 'DIFC Employment (DEWS)', 'Compliances', 'Payroll: wages paid and payslips issued', 'deadline', 'monthly',
   '2027-01-07', 5, 'Employment Law Art. 15, 18',
   'Wages paid within 7 days after the end of each pay period, with a payslip each pay period.',
   'Payroll register, bank transfer proof, payslips', null, null, 54),
  -- DIFC: event rules
  ('EV-REGCHG', 'DIFC Registrar', 'Event rules', 'Change in registered details (directors, office, shares, articles): notify the Registrar', 'event', null,
   null, 0, 'Operating Law Art. 15; Companies Regs 4.2; Companies Law Art. 19', 'Notify within 30 days of the change.', 'Registrar filing receipt', 30, 'after the change', 70),
  ('EV-DPB', 'DIFC Data Protection Commissioner', 'Event rules', 'Personal data breach: notify the Commissioner', 'event', null,
   null, 0, 'DP Law Art. 41; DP Regs 8.1', 'Notify as soon as practicable (the law sets no fixed hour limit). Tell affected people if the risk is high (Art. 42).', 'Breach log, notification', 0, 'as soon as practicable', 71),
  ('EV-DSAR', 'DIFC Data Protection Commissioner', 'Event rules', 'Data subject request (access, deletion, etc.)', 'event', null,
   null, 0, 'DP Law Art. 33', 'Respond within 1 month of the verified request (extendable by up to 2 months with reasons).', 'Request and response', 30, 'after the verified request', 72),
  ('EV-PROC', 'DIFC Data Protection Commissioner', 'Event rules', 'New or changed processing: update the DP notification', 'event', null,
   null, 0, 'DP Regs 3.2.1', 'Amend the notification within 30 days.', 'Amended notification', 30, 'after the change', 73),
  ('EV-JOIN', 'DIFC Employment (DEWS)', 'Event rules', 'New employee joins: written contract (DEWS enrolment within 2 months)', 'event', null,
   null, 0, 'Employment Law Art. 14(1), 66(11)', 'Written contract within 7 days of the start date; enrol in DEWS within 2 months.', 'Signed contract, DEWS enrolment', 7, 'after the start date', 74),
  ('EV-LEAVE', 'DIFC Employment (DEWS)', 'Event rules', 'Employee leaves: final pay (visa cancelled within 30 days)', 'event', null,
   null, 0, 'Employment Law Art. 19(1), 57(3)', 'Final pay within 14 days after the termination date; visa cancelled within 30 days.', 'Final settlement, visa cancellation', 14, 'after the termination date', 75);

  insert into compliance_items (entity_id, code, regulator, category, particulars, kind, frequency, due_date,
                                reminder_days, rule_ref, condition, evidence, response_days, response_basis, sort_order)
  select e, s.code, s.regulator, s.category, s.particulars, s.kind, s.frequency, s.due_date,
         s.reminder_days, s.rule_ref, s.condition, s.evidence, s.response_days, s.response_basis, s.sort_order
  from _seed s
  where not exists (select 1 from compliance_items i where i.entity_id = e and i.code = s.code);
end $$;

notify pgrst, 'reload schema';
