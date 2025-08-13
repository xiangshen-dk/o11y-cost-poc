## PRD: Real-Time Cloud Cost Metrics in Cloud Monitoring

**Author:** [shenxiang@google.com](https://teams.googleplex.com/shenxiang)
**Status:** Draft
**Last Updated:** August 12, 2025

### **1. Overview**

This document outlines the requirements for a new feature that provides users with near real-time cost visibility for their Google Cloud services, directly within the Cloud Monitoring ecosystem. This will be achieved by creating a service that reads resource consumption metrics, joins them with pricing data from the Billing API, and writes the resulting cost data back to Cloud Monitoring as new, queryable custom metrics.

The initial pilot version (MVP) will focus exclusively on **Cloud Run**, enabling users to monitor, visualize, and alert on the estimated costs of their Cloud Run services with minimal latency.

### **2. The Problem**

Today, developers and operators have a significant blind spot when it comes to the immediate cost impact of their actions. Official billing data is often delayed by 24 hours or more, which can lead to several critical problems:

*   **Runaway Spend and "Billing Surprises":** A misconfigured service or an inefficient query can lead to enormous, unexpected bills overnight. The provided research highlights multiple instances, such as a developer accumulating a $14,000 BigQuery charge in just two hours or Midjourney facing a $365,000 bill for logs in a single day ([source](http://docs.google.com/document/d/1mITu9wADq_kgYCc71y_13p4XmA0aH2qpmReSP1So1mo?content_ref=a+user+of+a+google+managed+public+facing+bigquery+dataset+that+i+maintain+reached+out+horrified+over+a+14+000+gcp+bill+they+accidentally+wrote+some+reckless+queries+and+didn+t+have+cost+controls+set+up+they+reached+out+to+support+but+were+unable+to+get+the+costs)). These incidents damage customer trust and lead to high support costs, accounting for 20-30% of billing support tickets ([source](http://docs.google.com/document/d/1mITu9wADq_kgYCc71y_13p4XmA0aH2qpmReSP1So1mo?content_ref=per+max+sack+and+carlos+jesus+caro+in+billing+support+unexpected+billing+is+the+single+largest+issue+for+gcp+billing+support+accounting+for+20+30+of+the+volume+and+increasing+especially+with+ai+product+usage)).
*   **Blocked Adoption and Competitive Disadvantage:** The lack of real-time cost visibility is a direct blocker for major customer deals. For example, Squarepoint (a potential $15M annual spend) has explicitly stated they will wait for an on-premise solution if GCP cannot provide this capability ([source](http://docs.google.com/document/d/1mITu9wADq_kgYCc71y_13p4XmA0aH2qpmReSP1So1mo?content_ref=if+this+is+something+you+can+t+do+we+will+wait+on+prem+until+you+do)). Other cloud providers also suffer from this latency, giving GCP an opportunity to differentiate.
*   **Friction for AI/Agentic Workloads:** The rise of generative AI and agentic applications, which autoscale based on application logic, makes cost an even more critical and unpredictable variable ([source](http://docs.google.com/document/d/1mITu9wADq_kgYCc71y_13p4XmA0aH2qpmReSP1So1mo?content_ref=your+agent+may+decide+to+perform+actions+you+can+t+necessarily+predict+ahead+of+time)). Developers need to treat cost as a core metric alongside latency and quality, but lack the tools to do so effectively.

### **3. Architecture (MVP)**

The MVP will consist of a customer-deployed application, for example, running as a Cloud Run service. This service will be triggered periodically (e.g., by Cloud Scheduler).

**Components:**

1.  **Scheduler:** A Cloud Scheduler job triggers the cost calculation process at regular intervals (e.g., every 1-5 minutes).
2.  **Cost Calculation Service:** A lightweight service (e.g., Cloud Run container) that hosts the core logic.
3.  **Cloud Monitoring API:** Used to fetch raw usage metrics for Cloud Run.
4.  **Cloud Billing Catalog API:** Used to fetch pricing information for relevant Cloud Run SKUs.
5.  **Cloud Monitoring API (Write):** Used to push the calculated estimated cost metrics.

**Data Flow:**

1.  Cloud Scheduler triggers the Cost Calculation Service.
2.  The service queries the Cloud Monitoring API for Cloud Run usage metrics (e.g., `run.googleapis.com/container/billable_instance_time`).
3.  The service queries the Cloud Billing Catalog API to get the price per unit for the corresponding SKUs.
4.  The service joins the usage data with the pricing data, calculating the estimated cost.
5.  The service writes the result as a new `custom.googleapis.com/cloudrun/estimated_cost` metric to Cloud Monitoring, preserving all original labels.
6.  Users can then use the standard Cloud Monitoring tools (Dashboards, Metrics Explorer, Alerting) to interact with this new cost metric.

**Diagram:**

```mermaid
%%{init: {'theme': 'dark'}}%%
graph TD
    subgraph Customer Project
        A[Cloud Scheduler] --> B{Cost Calculation Service};
        B --> C[Cloud Monitoring API];
        B --> D[Cloud Billing Catalog API];
        C --> |Usage Data| B;
        D --> |Pricing Data| B;
        B --> |Estimated Cost Metric| E[Cloud Monitoring API];
        E --> F((Cloud Monitoring));
        F --> G[Dashboards / Alerts];
    end

    classDef blue fill:#e0f7fa,stroke:#188038;
    class A,B,C,D,E,F,G blue;
```

### **4. User Personas**

*   **Application Developer:** Wants to understand the cost implications of their code and service configurations without leaving their monitoring dashboards. Needs to quickly correlate cost spikes with deployments or code changes.
*   **FinOps Engineer / Cloud Cost Manager:** Responsible for monitoring and optimizing cloud spend. Needs granular, timely data to identify sources of waste and enforce budget discipline.

### **5. User Stories**

*   **As a Developer,** I want to see a chart of my Cloud Run service's estimated cost-per-hour on the same dashboard as its latency and error rates, so I can understand the performance and cost trade-offs of my latest deployment.
*   **As a Developer,** I want to set an alert that notifies me via Slack if the estimated cost of my Cloud Run service increases by more than 50% in a 10-minute period, so I can immediately investigate potential issues.
*   **As a FinOps Engineer,** I want to view the top 10 most expensive Cloud Run services over the last 24 hours, grouped by a custom `team` label, so I can identify which teams are responsible for the most spend.

### **6. Product Requirements (MVP for Cloud Run)**

The initial release will be a proof-of-concept focused on Cloud Run. We will provide customers with a deployable solution (e.g., a lightweight Cloud Run container) that performs the following functions:

| **ID** | **Requirement** | **Details** |
| :--- | :--- | :--- |
| **1.1** | **Ingest Cloud Run Usage Metrics** | The service must periodically query the Cloud Monitoring API to fetch usage metrics for all Cloud Run services in a given project. |
| **1.1.1** | MVP Metrics | At a minimum, the following `google.api.MetricDescriptor` metrics must be supported: `run.googleapis.com/container/billable_instance_time`, `run.googleapis.com/container/network/sent_bytes_count`, and `run.googleapis.com/request_count` ([source](http://docs.google.com/document/d/1mITu9wADq_kgYCc71y_13p4XmA0aH2qpmReSP1So1mo?content_ref=cloud+run+container+billable_instance_time+container+network+sent_bytes_count+run+googleapis+com+request_count)). |
| **1.2** | **Retrieve Pricing Information** | The service must call the Cloud Billing Catalog API to retrieve pricing information for the SKUs corresponding to the Cloud Run usage metrics. |
| **1.2.1** | Pricing API Usage | The implementation should use the official **Public Pricing API** unless it proves insufficient for this use case ([Pricing API (aka Catal...](http://g3doc.corp.google.com/cloud/billing/g3doc/pricing/apis/catalog_v2.md?content_ref=important+all+new+user+facing+scenarios+should+go+through+the+public+pricing+api+unless+an+exception+is+granted)). |
| **1.2.2** | Custom Pricing | The solution must be able to retrieve either list pricing or customer-specific negotiated prices associated with the project's billing account ([source](http://docs.google.com/document/d/1mITu9wADq_kgYCc71y_13p4XmA0aH2qpmReSP1So1mo?content_ref=if+you+have+a+contract+with+custom+pricing+you+can+also+use+the+pricing+api+to+get+the+custom+prices+associated+with+your+cloud+billing+account)). |
| **1.3** | **Calculate Estimated Cost** | The service will join the usage data with the pricing data to calculate an estimated cost for each time series. The mapping between usage metrics and pricing SKUs must be maintained within the service. |
| **1.4** | **Publish Custom Metrics** | The calculated cost data must be written back to Cloud Monitoring as a new custom metric (e.g., `custom.googleapis.com/cloudrun/estimated_cost`). |
| **1.4.1**| **Preserve Labels** | The new cost metric **must** inherit all the resource and metric labels from the original usage metric. This is critical for allowing users to slice, dice, and group the cost data meaningfully. |
| **1.5** | **Leverage Monitoring Features** | Users must be able to use the new cost metric seamlessly with existing Cloud Monitoring features, including Metrics Explorer, Dashboards, and Alerting. No new UI is required for the MVP. |

### **7. Success Metrics**

*   **Adoption:** Number of customers who deploy the solution and number of active `estimated_cost` metrics being written.
*   **Engagement:** Number of dashboards and alert policies created based on the new cost metrics.
*   **Customer Feedback:** Direct feedback from pilot customers (including Squarepoint) on whether the solution addresses their pain points.
*   **Support Ticket Reduction:** A measurable decrease in the volume of "billing surprise" support tickets for Cloud Run over a 6-month period.

### **8. Future Considerations (Post-MVP)**

If the pilot is successful, we will look to expand the offering:

*   **Product Expansion:** Add support for other high-spend services, including GKE, GCE, BigQuery, and Vertex AI.
*   **Tighter Integration:** Evolve the solution from a customer-deployed script into a fully-managed, native Cloud Monitoring feature.
*   **Advanced Features:** Incorporate support for Committed Use Discounts (CUDs), Sustained Use Discounts (SUDs), and more complex billing models.

### **9. Out of Scope for MVP**

*   **Services other than Cloud Run.**
*   **Cost calculation involving complex discounts** such as CUDs, SUDs, or spend-based discounts. The initial version will focus on list price or basic custom contract pricing.
*   **A new UI/Explorer for cost.** The feature will rely entirely on existing Cloud Monitoring surfaces.
*   **Guaranteed accuracy against the final bill.** This tool is for near real-time estimation and trend analysis, not for authoritative billing records. This must be clearly communicated to users.

***