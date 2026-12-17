// broker/setup_credentials.py writes broker_credentials.h with the EMQX Cloud deployment address,
// the password of archive-01 and the root CA of the broker certificate; that file is not committed.
#pragma once

#define BROKER_HOST "xxxxxxxx.ala.eu-central-1.emqxsl.com"
#define DEVICE_PASSWORD "generated-password"

static const char BROKER_ROOT_CA[] = R"PEM(-----BEGIN CERTIFICATE-----
...
-----END CERTIFICATE-----
)PEM";
