# APCOA FLOW for Home Assistant

Some supermarket car parks are free for the first hour or two, but only if you start the parking in the APCOA FLOW app. With this integration, Home Assistant can do it for you.

## What you can do

- Start free parking without opening the app
- Check whether parking is free where you are, and for how long
- See where each of your cars is parked and until when
- Stop parking when you leave

## Ways to use it

- **Hands-free:** parking starts by itself when your car arrives at the shop, and your phone tells you how long you can stay.
- **One tap:** a "Park here" button on your dashboard starts parking wherever you are.
- **Reminder:** you get a notification when your free time is about to run out.

## Before you start

- **It only handles free parking.** I don't use paid parking, so I have no way to test it.
- **It's only been tried in Poland.** APCOA FLOW also works in other countries. If you try it there, let me know how it goes.
- **It's unofficial.** APCOA doesn't support it, and it may stop working if they change their app.
- **Use it at your own risk.** Before you head into the shop, take a quick look to make sure parking has started.

<!-- ha-marketplace:exclude-start -->
## Installation

Search for **APCOA FLOW** in the Home Assistant Marketplace, install it and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Setup

First, add your cars and a payment method in the APCOA app. You need a payment method even for free parking. In Poland, BLIK is enough.

Then, in Home Assistant:

1. Go to **Settings → Devices & services → Add integration** and pick **APCOA FLOW**.
2. Sign in with your phone number (with the country code) and password.

## Examples

### Start parking when the car arrives at a shop

You need a `device_tracker` for the car and a zone around the car park.

```yaml
alias: Park at the supermarket
triggers:
  - trigger: zone
    entity_id: device_tracker.my_car
    zone: zone.supermarket
    event: enter
actions:
  - action: apcoa_flow.start_parking
    target:
      device_id: YOUR_CAR
    data:
      location:
        latitude: "{{ state_attr('device_tracker.my_car', 'latitude') }}"
        longitude: "{{ state_attr('device_tracker.my_car', 'longitude') }}"
```

### Tell me when the car is parked

This works no matter how you started parking, even if you used the APCOA app.

```yaml
alias: Car parked
triggers:
  - trigger: event.received
    target:
      entity_id: event.my_car_parking
    options:
      event_type:
        - parked
actions:
  - action: notify.mobile_app_my_phone
    data:
      message: >
        Parked at {{ trigger.to_state.attributes.car_park }}
        until {{ (as_datetime(trigger.to_state.attributes.end) | as_local).strftime('%H:%M') }}
```

### Start parking with one button on a dashboard

No tracker in the car? Use your phone's location. Create a script:

```yaml
park_here:
  alias: Park here
  icon: mdi:parking
  sequence:
    - action: apcoa_flow.start_parking
      target:
        device_id: YOUR_CAR
      data:
        location:
          latitude: "{{ state_attr('device_tracker.my_phone', 'latitude') }}"
          longitude: "{{ state_attr('device_tracker.my_phone', 'longitude') }}"
```

Then add a button for it:

```yaml
type: button
name: Park here
icon: mdi:parking
tap_action:
  action: perform-action
  perform_action: script.park_here
```

If parking can't start, you'll see an error on the dashboard.

### Get a reminder before the time runs out

```yaml
alias: Parking ends soon
triggers:
  - trigger: time
    at:
      entity_id: sensor.my_car_parking_end
      offset: "-00:15:00"
actions:
  - action: notify.mobile_app_my_phone
    data:
      message: "15 minutes of parking left"
```

You won't get the reminder if you stop parking early.

### Show the parking on a dashboard

A badge that counts down and disappears when the parking ends:

```yaml
type: entity
entity: sensor.my_car_parking_end
name: Parking
icon: mdi:parking
show_name: true
state_content:
  - car_park
  - state
time_format: relative
visibility:
  - condition: state
    entity: sensor.my_car_parking_end
    state_not: unknown
  - condition: state
    entity: sensor.my_car_parking_end
    state_not: unavailable
```

## Sensors

Each car has two sensors:

| Sensor | Parked | Not parked |
|---|---|---|
| Car park | `Supermarket, Main Street 1` | `not_parked` (shown as "None") |
| Parking end | date and time | `unknown` |

**Parking end** also has the attributes `car_park` and `started`.

Parking you start in the APCOA app shows up here within 5 minutes.

## Events

Each car also has a **Parking** event, which you can use as a trigger. It fires for parking started in the APCOA app too, within 5 minutes.

| Event | When |
|---|---|
| Car parked (`parked`) | Parking has started |
| Parking ended (`ended`) | Parking was stopped or its time ran out |

Both come with `car_park` and `end`.

## Actions

To find the actions, pick your car in the automation editor, or open the car's page and choose **Add to…**. Each action works with one car at a time.

### `apcoa_flow.start_parking`

Finds the nearest APCOA car park and starts parking there.

If parking there isn't free, you get an error and nothing starts. Paid parking isn't supported.

| Field | Required | |
|---|---|---|
| `location` | yes | `latitude` and `longitude` of the car. |
| `duration` | no | How long to park. Defaults to the car park's usual time. At supermarkets, that's normally the whole free period. |
| `radius` | no | How far away the car park can be, in metres. Default: 100. |

Returns `car_park` and `end`.

### `apcoa_flow.check_parking`

Checks whether you could park, without starting anything. It takes the same fields as `start_parking` and returns:

- `can_start`: whether `start_parking` should work
- `reason`: why it wouldn't work: `not_free`, `already_parked`, `cannot_start` or `no_payment_method`
- `car_park`, `distance` (in metres), `price`, `currency`, `end`

### `apcoa_flow.stop_parking`

Stops the car's current parking.

## Thanks

Thanks to [apcoa-flow-mcp](https://github.com/Kusnierz-Maciej/apcoa-flow-mcp) for documenting the API.
