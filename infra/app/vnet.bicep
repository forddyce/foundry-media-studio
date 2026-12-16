@description('Virtual network name.')
param vNetName string

param location string = resourceGroup().location
param tags object = {}

@description('Subnet for storage private endpoints.')
param peSubnetName string = 'private-endpoints-subnet'

@description('Subnet delegated to the Flex Consumption app for VNet integration.')
param appSubnetName string = 'app'

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: vNetName
  location: location
  tags: tags
  properties: {
    addressSpace: {
      addressPrefixes: [
        '10.0.0.0/16'
      ]
    }
    subnets: [
      {
        name: peSubnetName
        properties: {
          addressPrefix: '10.0.1.0/24'
          privateEndpointNetworkPolicies: 'Disabled'
          privateLinkServiceNetworkPolicies: 'Enabled'
          defaultOutboundAccess: false
        }
      }
      {
        name: appSubnetName
        properties: {
          addressPrefix: '10.0.2.0/24'
          privateEndpointNetworkPolicies: 'Disabled'
          privateLinkServiceNetworkPolicies: 'Enabled'
          // The app calls public Foundry endpoints and downloads finished clips, so it needs outbound internet.
          defaultOutboundAccess: true
          delegations: [
            {
              name: 'flex-consumption'
              properties: {
                serviceName: 'Microsoft.App/environments'
              }
            }
          ]
        }
      }
    ]
  }
}

output vnetName string = vnet.name
output peSubnetName string = peSubnetName
output appSubnetID string = '${vnet.id}/subnets/${appSubnetName}'
