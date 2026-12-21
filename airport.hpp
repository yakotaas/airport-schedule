#pragma once
#include "httplib.h"

void registerAirportRoutes(httplib::Server& server);
const char* setting(const char* name, const char* fallback);
