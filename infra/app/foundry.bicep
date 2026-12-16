@description('Foundry (AIServices) account name; also used as the custom subdomain.')
param name string

param location string = resourceGroup().location
param tags object = {}

@description('Foundry project name.')
param projectName string

@description('Model deployments: [{ name, model: { format, name, version }, sku: { name, capacity } }]')
param deployments array = []

resource account 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: name
  location: location
  tags: tags
  kind: 'AIServices'
  sku: {
    name: 'S0'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    customSubDomainName: name
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: true
    allowProjectManagement: true
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' = {
  parent: account
  name: projectName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: 'Media Studio'
    description: 'Image, video, and audio generation for the Foundry Media Studio MCP server.'
  }
}

// Deploy sequentially; parallel deployments on one account conflict.
@batchSize(1)
resource modelDeployments 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = [
  for d in deployments: {
    parent: account
    name: d.name
    sku: d.sku
    properties: {
      model: d.model
      versionUpgradeOption: 'NoAutoUpgrade'
    }
    dependsOn: [
      project
    ]
  }
]

output name string = account.name
output resourceId string = account.id
output endpoint string = account.properties.endpoint
output projectName string = project.name
