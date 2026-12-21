#include <iostream>
#include <vector>
#include <limits>
#include <algorithm>
#include <fstream>
#include <sstream>
#include "airport.hpp"
#include "httplib.h"
#include <nlohmann/json.hpp>

using json = nlohmann::json;

void quickSort(std::vector<int>& arr, int low, int high) {
    int i = low;
    int j = high;
    int pivot = arr[low + (high - low) / 2];

    while (i <= j) {
        while (arr[i] < pivot)
            i++;

        while (arr[j] > pivot)
            j--;

        if (i <= j) {
            std::swap(arr[i], arr[j]);
            i++;
            j--;
        }
    }

    if (low < j)
        quickSort(arr, low, j);

    if (i < high)
        quickSort(arr, i, high);
}

int main() {
    httplib::Server server;
    server.set_payload_max_length(1024 * 1024);
    registerAirportRoutes(server);

    server.Post("/api/v1/vector/sort",
        [](const httplib::Request& req, httplib::Response& res) {

        json data = json::parse(req.body, nullptr, false);

        if (data.is_discarded() || !data.is_object() ||
            !data.contains("numbers") ||
            !data["numbers"].is_array() ||
            data["numbers"].empty()) {

            res.status = 400;
            res.set_content(
                R"({"error":"Expected a non-empty array of integers"})",
                "application/json"
            );
            return;
        }

        std::vector<int> numbers;

        for (const auto& value : data["numbers"]) {

            if (!value.is_number_integer() &&
                !value.is_number_unsigned()) {

                res.status = 400;
                res.set_content(
                    R"({"error":"All elements must be integers"})",
                    "application/json"
                );
                return;
            }

            if (value.is_number_unsigned()) {
                auto number = value.get<json::number_unsigned_t>();

                if (number > static_cast<json::number_unsigned_t>(
                    std::numeric_limits<int>::max())) {

                    res.status = 400;
                    res.set_content(
                        R"({"error":"Integer is out of range"})",
                        "application/json"
                    );
                    return;
                }

                numbers.push_back(static_cast<int>(number));
            }
            else {
                auto number = value.get<json::number_integer_t>();

                if (number < std::numeric_limits<int>::min() ||
                    number > std::numeric_limits<int>::max()) {

                    res.status = 400;
                    res.set_content(
                        R"({"error":"Integer is out of range"})",
                        "application/json"
                    );
                    return;
                }

                numbers.push_back(static_cast<int>(number));
            }
        }

        std::vector<int> original = numbers;

        if (numbers.size() > 1) {
            quickSort(numbers, 0,
                static_cast<int>(numbers.size()) - 1);
        }

        json response;
        response["original"] = original;
        response["sorted"] = numbers;

        res.set_content(response.dump(4), "application/json");
    });

    server.Get("/openapi\\.(yaml|json)",
        [](const httplib::Request&, httplib::Response& res) {
            std::ifstream file(setting("OPENAPI_FILE", "openapi.yaml"), std::ios::binary);
            if (!file) {
                res.status = 500;
                res.set_content(R"({"error":{"code":"SPEC_UNAVAILABLE","message":"OpenAPI file unavailable"}})", "application/json");
                return;
            }
            std::ostringstream content;
            content << file.rdbuf();
            res.set_content(content.str(), "application/json; charset=utf-8");
        });

    server.Get("/swagger",
        [](const httplib::Request&, httplib::Response& res) {

        const std::string html = R"HTML(
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <title>Swagger UI - Airport Server API</title>

    <link rel="stylesheet"
          href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css">
</head>
<body>
    <div id="swagger-ui"></div>

    <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>

    <script>
        SwaggerUIBundle({
            url: "/openapi.yaml",
            dom_id: "#swagger-ui"
        });
    </script>
</body>
</html>
)HTML";

        res.set_content(html, "text/html; charset=utf-8");
    });

    const int port = std::stoi(setting("PORT", "8080"));
    std::cout << "Airport Server listening on port " << port << std::endl;
    return server.listen(setting("BIND_HOST", "127.0.0.1"), port) ? 0 : 1;
}
