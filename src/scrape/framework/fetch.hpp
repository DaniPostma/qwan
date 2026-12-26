#pragma once

// Integration boundary with A30 (fetch + parse). The crawler framework never
// performs network I/O or HTML parsing itself; it schedules FetchRequests,
// consumes FetchResponses asynchronously, and forwards FetchedDocuments to a
// DocumentSink (A31 pipeline) and discovered link candidates through parsers
// supplied by the caller.

#include "clock.hpp"
#include "types.hpp"

#include <functional>
#include <future>
#include <string>
#include <utility>
#include <vector>

namespace qwan::scrape {

// Asynchronous HTTP(S) fetch implementation supplied by A30. Implementations
// must honor CancellationToken (set FetchResponse::cancelled) and should
// follow redirects up to FetchRequest::max_redirects, reporting the final URL
// in FetchResponse::final_url and the redirect count in redirect_count.
// Transport-level failures set FetchResponse::ok=false and error text; HTTP
// error statuses still set ok=true with the status code.
class FetchClient {
 public:
  virtual ~FetchClient() = default;
  virtual std::future<FetchResponse> fetch(const FetchRequest& request,
                                           const CancellationToken& cancel) = 0;
};

// Wraps a synchronous fetch function. With async_launch=true each call runs on
// a detached std::async worker so the crawler can honor concurrency limits;
// with async_launch=false the handler runs inline (useful for tests/replay).
class SyncFetchClient final : public FetchClient {
 public:
  using Handler = std::function<FetchResponse(const FetchRequest&, const CancellationToken&)>;

  explicit SyncFetchClient(Handler handler, bool async_launch = true)
      : handler_(std::move(handler)), async_launch_(async_launch) {}

  std::future<FetchResponse> fetch(const FetchRequest& request,
                                   const CancellationToken& cancel) override {
    if (!handler_) {
      std::promise<FetchResponse> promise;
      FetchResponse response;
      response.ok = false;
      response.error = "no fetch handler configured";
      promise.set_value(std::move(response));
      return promise.get_future();
    }
    if (cancel.cancelled()) {
      std::promise<FetchResponse> promise;
      FetchResponse response;
      response.ok = false;
      response.cancelled = true;
      response.error = "cancelled";
      promise.set_value(std::move(response));
      return promise.get_future();
    }
    if (!async_launch_) {
      std::promise<FetchResponse> promise;
      promise.set_value(invoke(request, cancel));
      return promise.get_future();
    }
    Handler handler = handler_;
    return std::async(std::launch::async,
                      [handler, request, cancel]() { return invoke_with(handler, request, cancel); });
  }

 private:
  static FetchResponse invoke_with(const Handler& handler, const FetchRequest& request,
                                   const CancellationToken& cancel) {
    FetchResponse response;
    try {
      response = handler(request, cancel);
    } catch (const std::exception& e) {
      response = FetchResponse();
      response.ok = false;
      response.error = std::string("fetch exception: ") + e.what();
    } catch (...) {
      response = FetchResponse();
      response.ok = false;
      response.error = "fetch exception";
    }
    return response;
  }
  FetchResponse invoke(const FetchRequest& request, const CancellationToken& cancel) const {
    return invoke_with(handler_, request, cancel);
  }

  Handler handler_;
  bool async_launch_ = true;
};

// Receives successfully fetched documents. A31's ingestion pipeline can adapt
// to this interface (or use CallbackDocumentSink). on_document takes ownership
// of the document body; observer exceptions are contained by the engine.
class DocumentSink {
 public:
  virtual ~DocumentSink() = default;
  virtual void on_document(FetchedDocument&& document) = 0;
  virtual void on_error(const std::string& /*message*/, const std::string& /*source_id*/,
                        const std::string& /*url*/) {}
};

class CallbackDocumentSink final : public DocumentSink {
 public:
  using Callback = std::function<void(FetchedDocument&&)>;
  explicit CallbackDocumentSink(Callback callback) : callback_(std::move(callback)) {}
  void on_document(FetchedDocument&& document) override {
    if (callback_) callback_(std::move(document));
  }

 private:
  Callback callback_;
};

// Optional HTML link extractor supplied by A30. Used by custom page-crawling
// adapters and by the built-in HTML link-following adapter; sitemap/feed
// adapters parse their own XML and do not require this interface.
class HtmlLinkParser {
 public:
  virtual ~HtmlLinkParser() = default;
  virtual void extract_links(const std::string& body, const std::string& content_type,
                             const std::string& base_url, std::vector<std::string>& out) = 0;
};

}  // namespace qwan::scrape
