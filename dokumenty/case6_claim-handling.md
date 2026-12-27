# Process Analysis: Motor Insurance Claim Handling

| | |
|---|---|
| Company | Severka Insurance (Pojišťovna Severka a.s.) |
| Project | Claims Handling Digitalization (CHD) |
| Document type | Business process analysis (TO-BE) |
| Version | 1.3 |
| Status | For approval |
| Date | 2 September 2026 |
| Prepared by | Business Analysis Department |

## Revision history

| Version | Date | Description |
|---|---|---|
| 1.0 | 12 June 2026 | First version |
| 1.2 | 20 August 2026 | Business rules and claim statuses added |
| 1.3 | 2 September 2026 | Comments from the Claims Department incorporated |

## 1. Purpose

This document describes the target (TO-BE) process for handling insurance claims under motor (comprehensive) insurance for passenger cars after the introduction of the client portal. It serves as input for the development and configuration of the affected systems and for the preparation of acceptance tests.

## 2. Scope

### 2.1 In scope

- reporting of vehicle damage by the client through the client portal,
- claim registration, including a check that the insurance policy is valid,
- damage assessment by a claims adjuster and setting of the indemnity amount,
- the decision on the claim (approval or rejection),
- indemnity payment,
- notification of the policyholder about the outcome.

### 2.2 Out of scope

- reporting of damage by phone through the call centre (the operator enters the report in the portal on behalf of the client; the process then continues in the same way),
- reports related to an invalid insurance policy: CLS does not register them and passes them to the Sales Department for resolution,
- investigation of suspected insurance fraud (handled by the Fraud Prevention Department),
- processing of the payment in the bank and its accounting,
- appeals of the policyholder against a rejection,
- recourse claims against the party at fault.

## 3. Roles

| Role | Description | Responsibility in the process |
|---|---|---|
| Policyholder (client) | Owner or operator of the insured vehicle | Reports the damage |
| Claims adjuster | Employee of the Claims Department | Assesses the damage, sets the indemnity amount, decides on the claim |
| Head of Claims | Head of the Claims Department | Monitors deadlines in reporting; does not take part in handling individual claims |
| Call centre operator | Customer line employee | Out of scope (see 2.2) |

## 4. Affected systems

| System | Abbreviation | Description | Owner |
|---|---|---|---|
| Client Portal | CP | Web and mobile application for clients | IT – Digital Channels |
| Claims System | CLS | Records of claims (claim files) and insurance policies, claims workflow | IT – Core Systems |
| Payment System | PS | Creation and sending of payment orders | Finance Department |
| Bank system | – | External system of the bank, out of scope | Bank |
| Data warehouse | DWH | Takes over claim data for reporting, out of scope | IT – Data |

## 5. Process overview (level 0)

| | |
|---|---|
| Process name | Claim handling |
| Trigger | The policyholder reports damage to the vehicle in the client portal |
| Participants | Policyholder, claims adjuster |
| Systems | CP, CLS, PS |
| Inputs | Insurance policy, damaged vehicle |
| Outputs | Insurance claim (settled), payment order (only for an approved claim), decision letter |
| Target time | Within 15 working days of reporting (SLA) |

The process consists of six steps that follow each other in the order given:

1 Damage reporting → 2 Claim registration → 3 Damage assessment → 4 Claim decision → 5 Indemnity payment (only for an approved claim) → 6 Policyholder notification

## 6. Step description (level 1)

### Step 1 – Damage reporting

- **Performed by:** policyholder
- **System:** CP

The policyholder logs in to the client portal and fills in the damage report form. The report contains a description of the damage (date, place and course of the accident) and photo documentation of the damaged vehicle (at least 3 photos). Submitting the form creates a new insurance claim in the status *Reported*. Submitting the report automatically starts step 2.

### Step 2 – Claim registration

- **Performed by:** CLS automatically
- **System:** CLS

CLS looks up the insurance policy for the report and checks that it is valid (BR-01). If the policy is valid, CLS registers the claim; from then on it is kept in CLS as a claim file. The claim moves to the status *Registered*.

### Step 3 – Damage assessment

- **Performed by:** claims adjuster
- **System:** CLS

The claims adjuster inspects the damaged vehicle and, based on the inspection, sets the indemnity amount (BR-04). The adjuster records the indemnity amount in the claim file in CLS. The claim moves to the status *Assessed*.

### Step 4 – Claim decision

- **Performed by:** claims adjuster
- **System:** CLS

The claims adjuster compares the indemnity amount with the terms of the insurance policy (scope of cover, agreed deductible) and either approves or rejects the claim (BR-02). The adjuster records the decision in CLS. The claim moves to the status *Approved* or *Rejected*.

### Step 5 – Indemnity payment

- **Performed by:** PS automatically
- **System:** PS
- **Condition:** only for a claim in the status *Approved*; for a rejected claim the step is skipped (BR-03).

PS creates a payment order for the indemnity amount and sends it to the bank. The claim moves to the status *Paid*.

### Step 6 – Policyholder notification

- **Performed by:** CLS automatically
- **System:** CLS, CP

CLS generates a decision letter: for an approved claim it states the indemnity amount, for a rejected claim the reason for rejection. CLS makes the letter available to the policyholder in the client portal.

## 7. Business rules

| ID | Rule |
|---|---|
| BR-01 | A claim can be registered only for a valid insurance policy. CLS does not register a report related to an invalid policy (further handling is out of scope). |
| BR-02 | The claims adjuster rejects the claim if the damage is not covered by the insurance policy or if the indemnity amount does not exceed the agreed deductible. In all other cases the adjuster approves the claim. |
| BR-03 | Indemnity can be paid only for an approved claim. |
| BR-04 | The indemnity amount is always set by the claims adjuster; CLS does not calculate it automatically. |

## 8. Claim statuses

| Status | Description | Set by | Final status |
|---|---|---|---|
| Reported | Report submitted from the portal | step 1 | no |
| Registered | Policy checked, claim kept in CLS as a claim file | step 2 | no |
| Assessed | Indemnity amount set | step 3 | no |
| Approved | The adjuster approved the claim | step 4 | no |
| Rejected | The adjuster rejected the claim | step 4 | yes |
| Paid | Payment order sent to the bank | step 5 | yes |

## 9. Data entities

| Entity | Description | Main attributes |
|---|---|---|
| Insurance claim (claim file) | Record of the reported damage | damage description, photo documentation, indemnity amount, status |
| Insurance policy | Motor insurance contract for the vehicle | policy number, scope of cover, deductible, status (valid / invalid) |
| Payment order | Order to pay the indemnity | amount, payee account, payment reference |
| Decision letter | Notification of the policyholder | outcome, indemnity amount or reason for rejection |

## 10. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-01 | Availability of the client portal at least 99.5 % per month. |
| NFR-02 | Photos max. 10 MB per file, formats JPG, PNG, HEIC. |
| NFR-03 | Claim data are retained for 10 years after the claim is closed (archiving, GDPR). |
| NFR-04 | Every change of claim status is written to the CLS audit log. |
| NFR-05 | Decision on the claim within 15 working days of reporting; payment sent within 2 working days of approval. |

## 11. Glossary

| Term | Meaning |
|---|---|
| Insurance claim | A loss event reported under an insurance policy. In CLS it is kept as a claim file; the terms claim, report and claim file are used in this document for the same record. |
| Claim handling | Processing of a claim from reporting to indemnity payment or rejection. |
| Indemnity | The amount the insurer pays to the policyholder. |
| Deductible | The part of the damage borne by the policyholder. |

## 12. Open issues

| ID | Issue | Status |
|---|---|---|
| OI-01 | Automatic approval of minor damage up to CZK 20,000 without a vehicle inspection | Considered for phase 2 |
| OI-02 | Connection to the vehicle register to verify the VIN | Waiting for IT decision |
