# Probe results — 2 request(s)


============================================================
  GET https://www.ticketsports.app/api/events/detail
============================================================
  params:  {"eventId": "88949"}

[get chain]   HTTP 200
  Content-Type:   application/json
  Response size:  17259 bytes
  Full response → probe-output/www_ticketsports_app_api_events_detail.txt

--- JSON structure ---
dict (42 keys):
  ['signUpDeadLine'] = '30/12/2026'
  ['regulationDocument'] = 'https://storagefileta.blob.core.windows.net/ticketagora/arquivos/evento/88949/dc1dded02194449b9255c9df68c3f265639298224204054221.pdf'
  ['hasKitInfo'] = False
  ['hasPlacing'] = False
  ['idOrganizer'] = 0
  ['modalities'] = None
  ['moreEvents'] (list):
    list (0 items):
  ['contactOrganizerIsEnabled'] = False
  ['eventContents'] (list):
    list (1 items):
      [0] sample:
        dict (2 keys):
          ['title'] = 'SOBRE O EVENTO'
          ['description'] = '\r\n\r\n<div style="max-width:650px;width:100%;margin:0 auto;font-family:Arial,sans-serif;color:#253341;line-height:1.6;box-sizing:border-b…
  ['description'] = 'Confira o evento 15K BRASÍLIA, organizado por BRUNO DO NASCIMENTO EVENTOS, VIAGENS E TURISMO no dia 24/01/2027.'
  ['activityType'] = 'fitness.course'
  ['sharingText'] = 'Dá um olhada neste evento que encontrei no Ticket Sports: 15K BRASÍLIA - https://www.ticketsports.com.br/e/15K+BRASÍLIA-88949'
  ['showRelatedEvents'] = True
  ['showEventStore'] = False
  ['isSportsWeekParticipant'] = False
  ['registrationButtonText'] = 'INSCREVA-SE'
  ['isAcceptingRegistration'] = True
  ['paymentMethods'] (dict):
    dict (3 keys):
      ['cardInstallments'] = 2
      ['pI'] = True
      ['bankSlip'] = True
  ['linkLP'] = None
  ['gooleCode'] = ''
  ... (22 more keys)

============================================================
  GET https://brasilcorrida.com.br/api/src/Site/EventoDetalhe.php
============================================================
  params:  {"eventoToken": "15k-brasilia-2026"}

[get chain]   HTTP 200
  Content-Type:   application/json; charset=UTF-8
  Response size:  14627 bytes
  Full response → probe-output/brasilcorrida_com_br_api_src_Site_EventoDetalhe_php.txt

--- JSON structure ---
dict (101 keys):
  ['eve_id'] = 4795
  ['eve_adm'] = '10'
  ['eve_servico_cont'] = 'I'
  ['eve_data_evento'] = '2027-01-24'
  ['eve_nome'] = '15K BRASÍLIA 2026'
  ['eve_mod_id'] = 477
  ['eve_limite_insc'] = 1000
  ['eve_total_insc'] = 507
  ['eve_mostra_insc'] = 'N'
  ['eve_data_insc_ini'] = '2026-11-09'
  ['eve_hora_insc_ini'] = '00:00:00'
  ['eve_data_insc_fim'] = '2027-01-23'
  ['eve_hora_insc_fim'] = '23:59:00'
  ['eve_status'] = 'A'
  ['eve_destaque'] = 'S'
  ['eve_hora_largada'] = '07:00:00'
  ['eve_org_id'] = 344
  ['eve_mostra_org'] = 'N'
  ['eve_mostra_quadros_distancias'] = 'S'
  ['eve_img_destaque'] = 'brasilcorrida/eventos/rszd-edcdfa69d202a5dd228524e823bff1a3e75a6e64.jpg'
  ... (81 more keys)
